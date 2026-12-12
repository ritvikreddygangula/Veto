"""FastAPI application factory for the Veto HTTP API."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from time import perf_counter_ns

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response
from starlette.background import BackgroundTask

from veto.api.admin import make_admin_guard
from veto.api.body import parse_body
from veto.api.errors import install_error_handlers, store_errors
from veto.api.middleware import AccessLogMiddleware, BodyLimitMiddleware
from veto.api.models import (
    ApprovalDecisionRequest,
    CheckRequest,
    ResultRequest,
    approval_json,
    call_json,
    call_status_json,
    check_json,
    policies_json,
    run_json,
)
from veto.api.notify import Notifier, safely
from veto.engine import Call, Engine, RunState
from veto.state.base import CheckInput, Decided, Outcome, Store, utc_now


def create_app(
    engine: Engine,
    store: Store,
    *,
    clock: Callable[[], datetime] = utc_now,
    admin_token: str | None = None,
    notifier: Notifier | None = None,
) -> FastAPI:
    """Build the Veto app. Interactive docs are off. Only admin endpoints need a token."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await store.open()
        try:
            yield
        finally:
            close = getattr(notifier, "aclose", None)
            if close is not None:
                await close()
            await store.close()

    app = FastAPI(title="Veto", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    install_error_handlers(app)
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(AccessLogMiddleware)  # outermost, so it sees 413s

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        try:
            await store.ping()
        except Exception:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ok"})

    @app.post("/v1/check")
    async def check(request: Request) -> JSONResponse:
        body = await parse_body(request, CheckRequest)
        now = clock()
        t0 = perf_counter_ns()
        call = Call(body.run_id, body.agent_id, body.tool, body.args)

        def decide(state: RunState) -> Decided:
            decision = engine.evaluate(call, state, now)
            return Decided(decision, (perf_counter_ns() - t0) // 1000)

        inp = CheckInput(body.run_id, body.agent_id, body.tool, body.args, body.idempotency_key)
        with store_errors():
            record, replayed = await store.check(inp, decide)
        request.state.log_fields = {
            "run_id": record.run_id,
            "tool": record.tool,
            "decision": record.decision,
            "policy_ids": [v.policy_id for v in record.violations],
        }
        notify = None
        if notifier is not None and record.decision == "require_approval" and not replayed:
            notify = BackgroundTask(safely(notifier), record)
        return JSONResponse(check_json(record), background=notify)

    @app.post("/v1/calls/{call_id}/result")
    async def report_result(call_id: str, request: Request) -> Response:
        body = await parse_body(request, ResultRequest)
        with store_errors():
            await store.report_result(call_id, body.status, body.result)
        return Response(status_code=204)

    admin = [Depends(make_admin_guard(admin_token))]

    @app.get("/v1/approvals", dependencies=admin)
    async def list_approvals(limit: int = Query(100, ge=1, le=500)) -> JSONResponse:
        pending = await store.list_pending(limit)
        return JSONResponse({"approvals": [approval_json(r) for r in pending]})

    async def decide(call_id: str, request: Request, outcome: Outcome) -> JSONResponse:
        body = await parse_body(request, ApprovalDecisionRequest)
        with store_errors():
            record = await store.decide_approval(call_id, outcome, body.reviewer, body.reason)
        request.state.log_fields = {
            "run_id": record.run_id,
            "call_id": record.call_id,
            "outcome": outcome,
        }
        return JSONResponse(call_json(record))

    @app.post("/v1/calls/{call_id}/approve", dependencies=admin)
    async def approve(call_id: str, request: Request) -> JSONResponse:
        return await decide(call_id, request, "approved")

    @app.post("/v1/calls/{call_id}/deny", dependencies=admin)
    async def deny(call_id: str, request: Request) -> JSONResponse:
        return await decide(call_id, request, "denied")

    @app.get("/v1/calls/{call_id}")
    async def get_call(call_id: str) -> JSONResponse:
        with store_errors():
            record = await store.get_call(call_id)
        return JSONResponse(call_status_json(record))

    @app.get("/v1/runs/{run_id}")
    async def get_run(run_id: str) -> JSONResponse:
        with store_errors():
            view = await store.get_run(run_id)
        return JSONResponse(run_json(view))

    @app.get("/v1/policies")
    async def get_policies() -> JSONResponse:
        return JSONResponse(policies_json(engine.policy_version, engine.policies))

    return app
