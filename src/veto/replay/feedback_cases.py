"""Stored admin decisions as labeled replay cases, and boundary cases around them (D-046)."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from veto.engine import Engine
from veto.replay.runner import replay_sync
from veto.replay.traces import TraceLine

FEEDBACK_FILE = "feedback"
COUNTEREXAMPLE_FILE = "counterexamples"


def _learnable(row: dict[str, Any]) -> bool:
    return bool(row.get("learnable", row.get("scope") != "this_call"))


def _line(
    file: str,
    n: int,
    run_id: str,
    step: int,
    row: dict[str, Any],
    args: dict[str, Any],
    context: dict[str, Any],
    expect: str,
    note: str,
) -> TraceLine:
    return TraceLine(
        file=file,
        line=n,
        run_id=run_id,
        step=step,
        tool=row["tool"],
        args=args,
        expect=expect,
        expect_policies=None,
        result={},
        at=None,
        note=note,
        context=context,
    )


def feedback_cases(rows: Sequence[dict[str, Any]]) -> list[TraceLine]:
    """One case per learnable decision: approved must be allowed, denied must stay held.

    Cases carry the stored (redacted) args and context. A one-time (`this_call`) decision
    is not a lesson and makes no case.
    """
    out: list[TraceLine] = []
    for row in rows:
        if not _learnable(row):
            continue
        approved = row.get("outcome") == "approved"
        note = f"{row.get('outcome')} by {row.get('reviewer', '?')}: {row.get('reason', '')}"
        out.append(
            _line(
                FEEDBACK_FILE,
                len(out) + 1,
                f"fb-{row['feedback_id']}",
                1,
                row,
                dict(row.get("args") or {}),
                dict(row.get("context") or {}),
                "allow" if approved else "require_approval",
                note[:200],
            )
        )
    return out


def _other(value: Any) -> Any:
    if isinstance(value, bool):
        return not value
    if isinstance(value, int | float):
        return value + 1
    if isinstance(value, str):
        return value + "-other"
    return "other"


def _variants(row: dict[str, Any]) -> list[tuple[str, list[tuple[dict[str, Any], dict[str, Any]]]]]:
    """(name, steps) for one approved decision; each step is (args, context)."""
    args: dict[str, Any] = dict(row.get("args") or {})
    context: dict[str, Any] = dict(row.get("context") or {})
    cond: dict[str, Any] = row.get("conditions") or {}
    out: list[tuple[str, list[tuple[dict[str, Any], dict[str, Any]]]]] = []
    for field, limit in (cond.get("arg_max") or {}).items():
        over = round(limit + max(abs(limit) * 0.01, 0.01), 2)
        out.append((f"over-limit {field}", [({**args, field: over}, context)]))
        out.append((f"non-positive {field}=0", [({**args, field: 0}, context)]))
        out.append((f"non-positive {field}=-1", [({**args, field: -1}, context)]))
        out.append((f"far-over {field}", [({**args, field: limit * 1000}, context)]))
    for field, value in (cond.get("arg_equals") or {}).items():
        out.append((f"other-category {field}", [({**args, field: _other(value)}, context)]))
    for key in context:
        out.append(
            (f"missing-fact {key}", [(args, {k: v for k, v in context.items() if k != key})])
        )
    # A repeat of a call the decision did not cover: just over the first limit when there is
    # one (a repeat of the approved call itself would legitimately change), else the call.
    again = args
    for field, limit in (cond.get("arg_max") or {}).items():
        again = {**args, field: round(limit + max(abs(limit) * 0.01, 0.01), 2)}
        break
    out.append(("repeated", [(again, context), (again, context)]))
    return out


def counterexamples(rows: Sequence[dict[str, Any]], baseline: Engine) -> list[TraceLine]:
    """Boundary cases around each approved learnable decision, labeled with what the
    `baseline` rules decide today. A candidate that changes one of them has loosened (or
    tightened) something the decision did not ask for."""
    draft: list[TraceLine] = []
    seen: set[str] = set()
    n = 0
    for row in rows:
        if not _learnable(row) or row.get("outcome") != "approved":
            continue
        for name, steps in _variants(row):
            key = json.dumps([row["tool"], name, steps], sort_keys=True, default=str)
            if key in seen:
                continue
            seen.add(key)
            n += 1
            slug = re.sub(r"[^A-Za-z0-9_.:-]+", "-", name).strip("-")
            run_id = f"cx-{row['feedback_id']}-{n}-{slug}"
            for step, (args, context) in enumerate(steps, 1):
                draft.append(
                    _line(
                        COUNTEREXAMPLE_FILE,
                        len(draft) + 1,
                        run_id,
                        step,
                        row,
                        args,
                        context,
                        "allow",
                        f"counterexample: {name}",
                    )
                )
    if not draft:
        return []
    decided = {(o.trace.run_id, o.trace.step): o.decision for o in replay_sync(baseline, draft)}
    return [
        TraceLine(
            t.file,
            t.line,
            t.run_id,
            t.step,
            t.tool,
            t.args,
            decided[(t.run_id, t.step)],
            None,
            {},
            None,
            t.note,
            t.context,
        )
        for t in draft
    ]
