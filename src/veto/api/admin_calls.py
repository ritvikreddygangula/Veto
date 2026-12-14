"""Admin reads for the dashboard: a page of calls, and one call's receipt.

Both carry arguments and context, so both are admin only, like `GET /v1/approvals`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

from veto.api.errors import store_errors
from veto.api.history import HISTORY_DAYS, user_history
from veto.api.models import call_json, rfc3339
from veto.engine import Violation
from veto.state.base import CallRecord, Store, utc_now


def call_summary(rec: CallRecord) -> dict[str, Any]:
    return {
        "call_id": rec.call_id,
        "run_id": rec.run_id,
        "tool": rec.tool,
        "args": rec.args,
        "decision": rec.decision,
        "observed": rec.observed_decision,
        "status": rec.status,
        "created_at": rfc3339(rec.created_at),
        "violations": [_brief(v) for v in rec.violations],
    }


def _brief(v: Violation) -> dict[str, Any]:
    out: dict[str, Any] = {"policy_id": v.policy_id, "message": v.message}
    if v.fix:
        out["fix"] = v.fix
    return out


def receipt(rec: CallRecord, agent_id: str, before: list[CallRecord]) -> dict[str, Any]:
    out = call_summary(rec)
    out.update(
        {
            "agent_id": agent_id,
            "policy_version": rec.policy_version,
            "latency_us": rec.latency_us,
            "context": rec.context,
            "result": rec.result,
            "reviewer": rec.reviewer,
            "review_reason": rec.review_reason,
            "reviewed_at": rfc3339(rec.reviewed_at) if rec.reviewed_at else None,
            "shadow": None
            if rec.shadow is None
            else {
                "version": rec.shadow.version,
                "decision": rec.shadow.decision,
                "violations": [_brief(v) for v in rec.shadow.violations],
            },
            "run_before": [
                {
                    k: call_json(r)[k]
                    for k in ("seq", "call_id", "tool", "args", "decision", "status", "created_at")
                }
                | {"observed": r.observed_decision}
                for r in before
            ],
        }
    )
    return out


def install_admin_call_routes(
    app: FastAPI,
    store: Store,
    admin: Sequence[Any],
    redact: Sequence[str] = (),
    clock: Callable[[], datetime] = utc_now,
) -> None:
    @app.get("/v1/admin/calls", dependencies=admin)
    async def list_calls(
        tool: str | None = Query(None, max_length=128),
        decision: str | None = Query(None, pattern="^(allow|block|require_approval)$"),
        status: str | None = Query(None, max_length=32),
        run_id: str | None = Query(None, max_length=200),
        before: str | None = Query(None, max_length=64),
        limit: int = Query(50, ge=1, le=500),
    ) -> JSONResponse:
        with store_errors():
            rows = await store.search_calls(
                tool=tool,
                decision=decision,
                status=status,
                run_id=run_id,
                before=before,
                limit=limit,
            )
        nxt = rows[-1].call_id if len(rows) == limit else None
        return JSONResponse({"calls": [call_summary(r) for r in rows], "next": nxt})

    @app.get("/v1/admin/calls/{call_id}", dependencies=admin)
    async def get_receipt(
        call_id: str, days: int = Query(HISTORY_DAYS, ge=1, le=90)
    ) -> JSONResponse:
        with store_errors():
            rec = await store.get_call(call_id)
            run = await store.get_run(rec.run_id)
            history = await user_history(store, rec, days, clock(), redact)
        before = [r for r in run.calls if r.seq < rec.seq]
        return JSONResponse(receipt(rec, run.agent_id, before) | {"user_history": history})
