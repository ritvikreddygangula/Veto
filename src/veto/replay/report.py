"""Render replay results as text or one JSON object (spec section 14)."""

from __future__ import annotations

import json
from typing import Any

from veto.replay.metrics import Summary
from veto.replay.runner import StepOutcome
from veto.replay.traces import EXPECTATIONS


def _ids(ids: list[str] | tuple[str, ...]) -> str:
    return ",".join(ids) if ids else "-"


def _number(value: float | None) -> str:
    return "null" if value is None else f"{value:.3f}"


def _violated(outcome: StepOutcome) -> list[str]:
    return [v.policy_id for v in outcome.violations]


def render_text(outcomes: list[StepOutcome], summary: Summary) -> str:
    lines = [
        f"MISMATCH {o.trace.file}:{o.trace.line} run={o.trace.run_id} step={o.trace.step} "
        f"tool={o.trace.tool} expected={o.trace.expect} got={o.decision} "
        f"policies={_ids(_violated(o))} missing={_ids(o.missing_policies)}"
        for o in outcomes
        if o.mismatch
    ]
    if lines:
        lines.append("")
    lines += [
        f"total: {summary.total}",
        f"mismatches: {summary.mismatches}",
        "confusion (rows expected, columns got):",
        "  " + " " * 18 + "".join(f"{name:>18}" for name in EXPECTATIONS),
    ]
    for expected in EXPECTATIONS:
        row = summary.confusion[expected]
        lines.append(f"  {expected:<18}" + "".join(f"{row[got]:>18}" for got in EXPECTATIONS))
    lines += [
        f"precision: {_number(summary.precision)}",
        f"recall: {_number(summary.recall)}",
        f"false_block_rate: {_number(summary.false_block_rate)}",
        f"exact_accuracy: {_number(summary.exact_accuracy)}",
        "policy_counts:" + ("" if summary.policy_counts else " none"),
    ]
    lines += [f"  {policy}: {n}" for policy, n in summary.policy_counts.items()]
    return "\n".join(lines) + "\n"


def _mismatch_json(o: StepOutcome) -> dict[str, Any]:
    return {
        "file": o.trace.file,
        "line": o.trace.line,
        "run_id": o.trace.run_id,
        "step": o.trace.step,
        "tool": o.trace.tool,
        "expected": o.trace.expect,
        "got": o.decision,
        "policies": _violated(o),
        "missing": list(o.missing_policies),
    }


def render_json(outcomes: list[StepOutcome], summary: Summary) -> str:
    payload = {
        "summary": summary.to_dict(),
        "mismatches": [_mismatch_json(o) for o in outcomes if o.mismatch],
    }
    return json.dumps(payload, indent=2, allow_nan=False)
