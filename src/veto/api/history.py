"""What a user did before: the panel an admin reads before deciding a held call (D-057)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from veto.api.models import rfc3339
from veto.feedback import redact_args
from veto.state.base import HISTORY_STATUSES, CallRecord, Store

HISTORY_DAYS = 7
RECENT = 5
LOOKUP_LIMIT = 50


def user_id_of(context: dict[str, Any]) -> str | None:
    """The backend-asserted user, only when it is a non-empty string."""
    value = context.get("user_id")
    return value if isinstance(value, str) and value else None


def summarize(
    rows: Sequence[CallRecord], tool: str, days: int, redact: Sequence[str] = ()
) -> dict[str, Any]:
    """Counts for `tool` among `rows` (the user's earlier calls), plus the latest few of any tool.

    `nth` is what number this call is for the user: the earlier calls of the tool, plus this one.
    """
    same = [r for r in rows if r.tool == tool]
    counts = {
        "total": len(same),
        "allowed": sum(r.status in HISTORY_STATUSES for r in same),
        "held": sum(r.status == "pending_approval" for r in same),
        "denied": sum(r.status == "denied" for r in same),
        "blocked": sum(r.status == "blocked" for r in same),
    }
    amounts = [r.args.get("amount") for r in same]
    numeric = all(isinstance(a, int | float) and not isinstance(a, bool) for a in amounts)
    return {
        "days": days,
        "tool": tool,
        "counts": counts,
        "nth": len(same) + 1,
        "amount_total": float(sum(a for a in amounts if isinstance(a, int | float)))
        if same and numeric
        else None,
        "recent": [
            {
                "call_id": r.call_id,
                "tool": r.tool,
                "decision": r.decision,
                "status": r.status,
                "args": redact_args(r.args, redact),
                "created_at": rfc3339(r.created_at),
            }
            for r in rows[:RECENT]
        ],
    }


async def user_history(
    store: Store, rec: CallRecord, days: int, now: datetime, redact: Sequence[str]
) -> dict[str, Any] | None:
    user = user_id_of(rec.context)
    if user is None:
        return None
    rows = await store.calls_for_user(
        user, now - timedelta(days=days), exclude_call_id=rec.call_id, limit=LOOKUP_LIMIT
    )
    return summarize(rows, rec.tool, days, redact)
