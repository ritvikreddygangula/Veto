"""The check every suggestion passes before anyone sees it.

A candidate rule set must compile, and every labeled trace must still get its label. When a
baseline is given, every decision that differs from it is listed with the rules behind it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from veto.engine import Engine
from veto.policy import PolicyError, PolicySet
from veto.replay.metrics import Summary, summarize
from veto.replay.runner import StepOutcome, replay_sync
from veto.replay.traces import TraceLine


@dataclass(frozen=True, slots=True)
class DecisionChange:
    file: str
    line: int
    run_id: str
    step: int
    tool: str
    before: str
    after: str
    policies_before: tuple[str, ...]
    policies_after: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GateReport:
    compile_error: str | None
    outcomes: list[StepOutcome] = field(default_factory=list)
    summary: Summary | None = None
    changes: list[DecisionChange] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """Compiled, and every trace got its label."""
        return self.summary is not None and self.summary.mismatches == 0


def _fired(outcome: StepOutcome) -> tuple[str, ...]:
    return tuple(v.policy_id for v in outcome.violations)


def _changes(before: list[StepOutcome], after: list[StepOutcome]) -> list[DecisionChange]:
    return [
        DecisionChange(
            file=a.trace.file,
            line=a.trace.line,
            run_id=a.trace.run_id,
            step=a.trace.step,
            tool=a.trace.tool,
            before=b.decision,
            after=a.decision,
            policies_before=_fired(b),
            policies_after=_fired(a),
        )
        for b, a in zip(before, after, strict=True)
        if b.decision != a.decision
    ]


def gate(
    candidate: PolicySet,
    traces: list[TraceLine],
    baseline: PolicySet | None = None,
    *,
    baseline_outcomes: list[StepOutcome] | None = None,
) -> GateReport:
    """Compile the candidate, replay the traces, and list what changed against the baseline.

    Pass `baseline_outcomes` when gating many candidates, so the baseline replays once.
    Outcomes and changes come in replay order: by file, run id, step.
    """
    if not traces:
        raise ValueError("no traces to check the rules against")
    try:
        engine = Engine.from_policy_set(candidate)
    except PolicyError as exc:
        return GateReport(compile_error=str(exc))
    outcomes = replay_sync(engine, traces)
    changes: list[DecisionChange] = []
    if baseline_outcomes is None and baseline is not None:
        baseline_outcomes = replay_sync(Engine.from_policy_set(baseline), traces)
    if baseline_outcomes is not None:
        changes = _changes(baseline_outcomes, outcomes)
    return GateReport(None, outcomes, summarize(outcomes), changes)
