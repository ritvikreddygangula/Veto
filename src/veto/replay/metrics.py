"""Confusion matrix and metrics for a replay (spec section 14)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from veto.replay.runner import StepOutcome
from veto.replay.traces import EXPECTATIONS

_INTERCEPTED = frozenset({"block", "require_approval"})


def _ratio(numerator: int, denominator: int) -> float | None:
    """Exact count ratio, or None when the denominator is zero (never NaN)."""
    return numerator / denominator if denominator else None


@dataclass(frozen=True, slots=True)
class Summary:
    total: int
    mismatches: int
    confusion: dict[str, dict[str, int]]  # expected -> actual -> count
    tp: int
    fp: int
    fn: int
    tn: int
    precision: float | None
    recall: float | None
    false_block_rate: float | None
    exact_accuracy: float | None
    policy_counts: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "mismatches": self.mismatches,
            "confusion": {k: dict(v) for k, v in self.confusion.items()},
            "tp": self.tp,
            "fp": self.fp,
            "fn": self.fn,
            "tn": self.tn,
            "precision": self.precision,
            "recall": self.recall,
            "false_block_rate": self.false_block_rate,
            "exact_accuracy": self.exact_accuracy,
            "policy_counts": dict(self.policy_counts),
        }


def summarize(outcomes: list[StepOutcome]) -> Summary:
    confusion = {e: dict.fromkeys(EXPECTATIONS, 0) for e in EXPECTATIONS}
    counts: dict[str, int] = {}
    tp = fp = fn = tn = exact = mismatches = 0
    for o in outcomes:
        expect, got = o.trace.expect, o.decision
        confusion[expect][got] += 1
        exact += expect == got
        mismatches += o.mismatch
        want_hit, got_hit = expect in _INTERCEPTED, got in _INTERCEPTED
        if want_hit and got_hit:
            tp += 1
        elif got_hit:
            fp += 1
        elif want_hit:
            fn += 1
        else:
            tn += 1
        for v in o.violations:
            counts[v.policy_id] = counts.get(v.policy_id, 0) + 1
    return Summary(
        total=len(outcomes),
        mismatches=mismatches,
        confusion=confusion,
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        precision=_ratio(tp, tp + fp),
        recall=_ratio(tp, tp + fn),
        false_block_rate=_ratio(fp, fp + tn),
        exact_accuracy=_ratio(exact, len(outcomes)),
        policy_counts=dict(sorted(counts.items())),
    )
