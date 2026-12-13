"""Judge an automatic activation from the calls before and after it (D-054).

Two things count as trouble: failed results above the error limit, and a decision mix that
moved further than the limit from the mix of the previous version. Both need enough calls; a
quiet tool is "not judged", which is recorded as such and is never a reason to roll back.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from veto.auto.limits import AutoLimits
from veto.state.base import CallStats


@dataclass(frozen=True, slots=True)
class Verdict:
    trouble: str | None
    judged: bool
    numbers: dict[str, Any]


def _shift(before: CallStats, after: CallStats) -> float:
    kinds = set(before.by_decision) | set(after.by_decision)
    total = sum(
        abs(after.by_decision.get(k, 0) / after.total - before.by_decision.get(k, 0) / before.total)
        for k in kinds
    )
    return round(total / 2, 6)


def judge(before: CallStats, after: CallStats, limits: AutoLimits) -> Verdict:
    """`before` is the previous version's window, `after` the new version's."""
    need = limits.min_watch_calls
    error_rate = after.failed / after.reported if after.reported >= need else None
    shift = _shift(before, after) if before.total >= need and after.total >= need else None
    numbers: dict[str, Any] = {
        "error_rate": error_rate,
        "reported": after.reported,
        "mix_shift": shift,
        "calls_before": before.total,
        "calls_after": after.total,
    }
    trouble = None
    if error_rate is not None and error_rate > limits.max_error_rate:
        trouble = (
            f"error rate {error_rate:.0%} over {after.reported} results,"
            f" limit {limits.max_error_rate:.0%}"
        )
    elif shift is not None and shift > limits.max_mix_shift:
        trouble = f"decision mix shifted {shift:g}, limit {limits.max_mix_shift:g}"
    return Verdict(trouble, error_rate is not None or shift is not None, numbers)
