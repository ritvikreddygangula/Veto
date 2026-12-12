"""Shadow testing: evaluating a candidate rule set next to the active one (D-043 to D-045)."""

from __future__ import annotations

from datetime import datetime

from veto.engine import Call, Engine, RunState
from veto.state.base import ShadowResult
from veto.state.shadow_report import SCAN_CAP, build_report


def evaluate_candidate(
    candidate: Engine, call: Call, state: RunState, now: datetime
) -> ShadowResult:
    """What the candidate decides for a call, on the run state and time the active rules saw."""
    decision = candidate.evaluate(call, state, now)
    return ShadowResult(candidate.policy_version, decision.decision, list(decision.violations))


__all__ = ["SCAN_CAP", "build_report", "evaluate_candidate"]
