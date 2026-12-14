"""FastAPI application factory for the Veto HTTP API."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from time import perf_counter_ns
from typing import Literal

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response
from starlette.background import BackgroundTasks

from veto.api.admin import make_admin_guard
from veto.api.admin_calls import install_admin_call_routes
from veto.api.auto import install_auto_routes
from veto.api.body import parse_body
from veto.api.context import make_context_guard
from veto.api.errors import ApiError, install_error_handlers, store_errors
from veto.api.hints import install_hint_routes
from veto.api.history import HISTORY_DAYS, user_history
from veto.api.middleware import AccessLogMiddleware, BodyLimitMiddleware
from veto.api.models import (
    ActivateRequest,
    ApprovalDecisionRequest,
    CheckRequest,
    PublishRequest,
    ResultRequest,
    ShadowRequest,
    approval_json,
    call_json,
    call_status_json,
    check_json,
    feedback_json,
    policies_json,
    run_json,
    shadow_report_json,
    version_json,
    violation_json,
)
from veto.api.notify import Notifier, safely
from veto.api.runtime import PolicyRuntime, PublishError
from veto.api.suggestions import install_suggestion_routes
from veto.api.ui import register_ui
from veto.auto.promoter import AutoPromoter
from veto.engine import Call, Engine, RunState
from veto.feedback import (
    SCOPES,
    Conditions,
    FeedbackEntry,
    conditions_hold,
    parse_conditions,
    redact_args,
    redact_context,
)
from veto.shadow import evaluate_candidate
from veto.state.base import CheckInput, Decided, Outcome, Store, check_pending, utc_now


def create_app(
    engine: Engine,
    store: Store,
    *,
    clock: Callable[[], datetime] = utc_now,
    admin_token: str | None = None,
    notifier: Notifier | None = None,
    feedback_redact: Sequence[str] = (),
    policy_poll_seconds: float = 3.0,
    context_token: str | None = None,
    suggest_min_shadow: int = 20,
    auto_poll_seconds: float = 0.0,
    mode: Literal["enforce", "observe"] = "enforce",
) -> FastAPI:
    """Build the Veto app. Interactive docs are off. Only admin endpoints need a token."""

    runtime = PolicyRuntime(engine, store)
    require_context_token = make_context_guard(context_token)
    log = logging.getLogger("veto.api")

    async def follow_store() -> None:
        """Pick up versions another server published, every few seconds."""
        while True:
            await asyncio.sleep(policy_poll_seconds)
            try:
                await runtime.refresh()
            except Exception as exc:  # the store may be briefly unreachable
                log.warning("could not read the active rule set (%s)", type(exc).__name__)

    promoter = AutoPromoter(runtime, store, clock=clock, notify=getattr(notifier, "event", None))

    async def promote_on_a_timer() -> None:
        """Activate what is inside the limits and judge what was activated (D-052, D-054)."""
        while True:
            await asyncio.sleep(auto_poll_seconds)
            await promoter.run()  # never raises

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await store.open()
        pollers: list[asyncio.Task[None]] = []
        try:
            await runtime.sync()
            if policy_poll_seconds > 0:
                pollers.append(asyncio.create_task(follow_store()))
            if auto_poll_seconds > 0:
                pollers.append(asyncio.create_task(promote_on_a_timer()))
            yield
        finally:
            for task in pollers:
                task.cancel()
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
        return JSONResponse({"status": "ok", "mode": mode})

    async def run_shadow(
        cand: Engine, call: Call, state: RunState, now: datetime, call_id: str
    ) -> None:
        """Evaluate the candidate after the answer went out. Never raises (D-044)."""
        try:
            await store.record_shadow(call_id, evaluate_candidate(cand, call, state, now))
        except Exception as exc:
            log.warning("shadow evaluation failed (%s)", type(exc).__name__)

    @app.post("/v1/check")
    async def check(request: Request) -> JSONResponse:
        body = await parse_body(request, CheckRequest)
        if "context" in body.model_fields_set:
            require_context_token(request)  # before anything is stored
        now = clock()
        t0 = perf_counter_ns()
        context = body.context
        call = Call(body.run_id, body.agent_id, body.tool, body.args, context)
        live = runtime.engine  # read once: this check decides and reports on one rule set
        cand = runtime.candidate  # read once too: this check is shadowed by one candidate or none
        seen: list[RunState] = []

        def decide(state: RunState) -> Decided:
            seen.append(state)
            decision = live.evaluate(call, state, now)
            observed = None
            if mode == "observe" and decision.decision != "allow":
                # Let it through, keep the reasons, remember what the rules said (D-055).
                observed = decision.decision
                decision = dataclasses.replace(decision, decision="allow")
            return Decided(decision, (perf_counter_ns() - t0) // 1000, observed)

        inp = CheckInput(
            body.run_id, body.agent_id, body.tool, body.args, body.idempotency_key, context
        )
        with store_errors():
            record, replayed = await store.check(inp, decide)
        request.state.log_fields = {
            "run_id": record.run_id,
            "tool": record.tool,
            "decision": record.decision,
            "policy_ids": [v.policy_id for v in record.violations],
        }
        after = BackgroundTasks()
        if notifier is not None and record.decision == "require_approval" and not replayed:
            after.add_task(safely(notifier), record)
        if cand is not None and not replayed and seen:
            after.add_task(run_shadow, cand, call, seen[0], now, record.call_id)
        return JSONResponse(check_json(record), background=after if after.tasks else None)

    @app.post("/v1/calls/{call_id}/result")
    async def report_result(call_id: str, request: Request) -> Response:
        body = await parse_body(request, ResultRequest)
        with store_errors():
            await store.report_result(call_id, body.status, body.result)
        return Response(status_code=204)

    admin = [Depends(make_admin_guard(admin_token))]

    @app.get("/v1/approvals", dependencies=admin)
    async def list_approvals(
        limit: int = Query(100, ge=1, le=500), days: int = Query(HISTORY_DAYS, ge=1, le=90)
    ) -> JSONResponse:
        with store_errors():
            pending = await store.list_pending(limit)
            items = []
            now = clock()
            for rec in pending:
                run = await store.get_run(rec.run_id)
                history = await user_history(store, rec, days, now, feedback_redact)
                items.append(
                    approval_json(rec) | {"agent_id": run.agent_id, "user_history": history}
                )
        return JSONResponse({"approvals": items})

    def intent_error(message: str) -> ApiError:
        return ApiError(400, "invalid_intent", message)

    async def decide(call_id: str, request: Request, outcome: Outcome) -> JSONResponse:
        body = await parse_body(request, ApprovalDecisionRequest)
        with store_errors():
            held = await store.get_call(call_id)
            check_pending(held.status)  # a decided call is a 409, whatever the intent says
            run = await store.get_run(held.run_id)
        conditions = Conditions({}, {}, None)
        if body.scope == "category":
            try:
                conditions = parse_conditions(body.conditions)
            except ValueError as exc:
                raise intent_error(str(exc)) from None
            if conditions.empty:
                raise intent_error(
                    "category needs at least one condition (arg_max, arg_equals, agent_id)"
                )
            why = conditions_hold(conditions, held.args, run.agent_id)
            if why is not None:
                raise intent_error(f"the conditions do not describe this call: {why}")
        elif body.conditions is not None:
            raise intent_error(f"conditions only go with scope category, not {body.scope}")
        entry = FeedbackEntry(
            call_id=held.call_id,
            run_id=held.run_id,
            agent_id=run.agent_id,
            tool=held.tool,
            args=redact_args(held.args, feedback_redact),
            policy_version=held.policy_version,
            violations=[violation_json(v) for v in held.violations],
            outcome=outcome,
            reviewer=body.reviewer,
            reason=body.reason,
            scope=body.scope,
            conditions=conditions,
            context=redact_context(held.context, feedback_redact),
        )
        with store_errors():
            record = await store.decide_approval(
                call_id, outcome, body.reviewer, body.reason, entry
            )
        request.state.log_fields = {
            "run_id": record.run_id,
            "call_id": record.call_id,
            "outcome": outcome,
            "scope": body.scope,
        }
        return JSONResponse(call_json(record))

    @app.post("/v1/calls/{call_id}/approve", dependencies=admin)
    async def approve(call_id: str, request: Request) -> JSONResponse:
        return await decide(call_id, request, "approved")

    @app.post("/v1/calls/{call_id}/deny", dependencies=admin)
    async def deny(call_id: str, request: Request) -> JSONResponse:
        return await decide(call_id, request, "denied")

    @app.get("/v1/feedback", dependencies=admin)
    async def list_feedback(
        tool: str | None = Query(None, max_length=128),
        scope: str | None = Query(None, pattern="^(" + "|".join(SCOPES) + ")$"),
        limit: int = Query(100, ge=1, le=500),
    ) -> JSONResponse:
        rows = await store.list_feedback(tool=tool, scope=scope, limit=limit)
        return JSONResponse({"feedback": [feedback_json(r) for r in rows]})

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
        live = runtime.engine
        return JSONResponse(policies_json(live.policy_version, live.policies))

    def policy_error(exc: PublishError) -> ApiError:
        return ApiError(400, "invalid_policies", str(exc))

    @app.post("/v1/policies", dependencies=admin)
    async def publish(request: Request) -> JSONResponse:
        body = await parse_body(request, PublishRequest)
        try:
            with store_errors():
                stored, locked = await runtime.publish(body.policies, body.author, body.parent)
        except PublishError as exc:
            raise policy_error(exc) from None
        request.state.log_fields = {"policy_version": stored.version, "author": body.author}
        return JSONResponse({**version_json(stored), "locked_changed": locked})

    @app.get("/v1/policies/versions", dependencies=admin)
    async def list_versions() -> JSONResponse:
        with store_errors():
            await runtime.sync()
            active = await store.get_active_policy()
            versions = await store.list_policy_versions()
        return JSONResponse(
            {
                "active": None if active is None else active.version,
                "versions": [version_json(v) for v in versions],
            }
        )

    @app.get("/v1/policies/{version}", dependencies=admin)
    async def get_version(version: str) -> JSONResponse:
        with store_errors():
            stored = await store.get_policy_version(version)
        return JSONResponse(version_json(stored, content=True))

    @app.post("/v1/policies/{version}/activate", dependencies=admin)
    async def activate(version: str, request: Request) -> JSONResponse:
        body = await parse_body(request, ActivateRequest)
        try:
            with store_errors():
                stored = await runtime.activate(version, body.expected_active, body.actor)
        except PublishError as exc:
            raise policy_error(exc) from None
        request.state.log_fields = {"policy_version": stored.version, "author": body.actor}
        return JSONResponse(version_json(stored))

    @app.get("/v1/shadow", dependencies=admin)
    async def get_shadow(version: str | None = Query(None, max_length=200)) -> JSONResponse:
        with store_errors():
            await runtime.sync()
            cand = runtime.candidate
            which = version if version is not None else (cand.policy_version if cand else None)
            report = None if which is None else await store.shadow_report(which)
        return JSONResponse(
            {
                "candidate": None if cand is None else cand.policy_version,
                "active": runtime.engine.policy_version,
                "report": None if report is None else shadow_report_json(report),
            }
        )

    @app.post("/v1/shadow", dependencies=admin)
    async def set_shadow(request: Request) -> JSONResponse:
        body = await parse_body(request, ShadowRequest)
        try:
            with store_errors():
                row = await runtime.set_candidate(body.version, body.actor)
        except PublishError as exc:
            raise policy_error(exc) from None
        request.state.log_fields = {"candidate": row.version, "author": body.actor}
        return JSONResponse({"candidate": row.version})

    install_suggestion_routes(app, runtime, store, admin, clock, suggest_min_shadow)
    install_auto_routes(app, store, admin, promoter, clock)
    install_admin_call_routes(app, store, admin, feedback_redact, clock)
    install_hint_routes(app, runtime, store, admin)
    register_ui(app)
    return app
