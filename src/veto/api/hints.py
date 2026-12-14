"""Hints: what the admin's own repeated decisions would change in the rules (D-058).

A hint is the proposer's answer (the same one `veto suggestions generate` starts from) with
no trace gate. It is only shown. A rule changes through the suggestion lifecycle: generate
with traces, shadow, accept.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

from veto.api.errors import store_errors
from veto.api.models import feedback_json
from veto.api.runtime import PolicyRuntime
from veto.learn.propose import Proposal, propose
from veto.policy import PolicySet
from veto.state.base import Store

FEEDBACK_LIMIT = 500


def hint_json(p: Proposal) -> dict[str, Any]:
    return {
        "tool": p.tool,
        "rule_id": p.rule_id,
        "template": p.template,
        "outcome": "allow" if p.intended == "allow" else "require_approval",
        "count": len(p.feedback_ids),
        "feedback_ids": p.feedback_ids,
        "scope": p.scope.to_json(),
        "before": p.before,
        "after": p.after,
        "reason": p.reason,
        "next_step": (
            f"veto suggestions generate --traces <your traces> --tool {p.tool}"
            " (it tests the change against your traces first)"
        ),
    }


def install_hint_routes(
    app: FastAPI, runtime: PolicyRuntime, store: Store, admin: Sequence[Any]
) -> None:
    @app.get("/v1/admin/hints", dependencies=admin)
    async def hints(min_agree: int = Query(3, ge=1, le=100)) -> JSONResponse:
        await runtime.sync()
        active = PolicySet(runtime.engine.policies, runtime.engine.policy_version)
        with store_errors():
            rows = [feedback_json(r) for r in await store.list_feedback(limit=FEEDBACK_LIMIT)]
        found: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for item in propose(rows, active, min_agree=min_agree):
            if isinstance(item, Proposal):
                found.append(hint_json(item))
            else:
                skipped.append(
                    {"tool": item.tool, "reason": item.why, "feedback_ids": item.feedback_ids}
                )
        return JSONResponse({"hints": found, "skipped": skipped})
