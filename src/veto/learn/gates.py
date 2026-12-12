"""The gates a suggestion passes before it is stored (D-049).

Every check runs on the complete candidate rule set, not on the new expression alone. The
labels come from the people and the active rules, never from the candidate: a label that
would have to change to let the suggestion through is a failure, not something to relabel.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from veto.engine import Engine
from veto.learn.propose import Proposal
from veto.learn.scope import scope_matches
from veto.policy import PolicyError, PolicySet, dump_policies, parse_policies
from veto.policy.diff import diff_policies, locked_changes
from veto.replay.feedback_cases import counterexamples, feedback_cases
from veto.replay.runner import StepOutcome, replay_sync
from veto.replay.traces import TraceLine

CHECKS = ("compiles", "one-rule", "locked", "traces", "feedback", "counterexamples")
MAX_NAMED = 5


@dataclass(frozen=True, slots=True)
class GateCheck:
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True, slots=True)
class GateResult:
    passed: bool
    checks: list[GateCheck]
    expected_changes: dict[str, int]

    def to_json(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "checks": [
                {"name": c.name, "passed": c.passed, "detail": c.detail} for c in self.checks
            ],
            "expected_changes": dict(self.expected_changes),
        }


def _where(o: StepOutcome) -> str:
    return f"{o.trace.file}:{o.trace.line}"


def _named(items: Sequence[str]) -> str:
    shown = ", ".join(items[:MAX_NAMED])
    return shown + (f" and {len(items) - MAX_NAMED} more" if len(items) > MAX_NAMED else "")


def _pairs(
    base: Engine, cand: Engine, lines: list[TraceLine]
) -> list[tuple[StepOutcome, StepOutcome]]:
    return list(zip(replay_sync(base, lines), replay_sync(cand, lines), strict=True))


def _intended(p: Proposal, before: StepOutcome, after: StepOutcome) -> bool:
    t = after.trace
    return (
        before.decision != after.decision
        and after.decision == p.intended
        and scope_matches(p.scope, t.tool, t.args, t.context)
    )


def _trace_check(
    p: Proposal, pairs: list[tuple[StepOutcome, StepOutcome]], counts: Counter[str]
) -> GateCheck:
    problems: list[str] = []
    for before, after in pairs:
        changed = before.decision != after.decision
        if changed and _intended(p, before, after):
            counts[f"{before.decision} -> {after.decision}"] += 1
        elif changed:
            problems.append(
                f"{_where(after)} {before.decision} -> {after.decision} outside the scope"
            )
        if after.mismatch and not before.mismatch:
            problems.append(f"{_where(after)} would get its label wrong")
    if problems:
        return GateCheck("traces", False, "; ".join(dict.fromkeys(problems[: MAX_NAMED + 1])))
    return GateCheck("traces", True, f"{len(pairs)} traces: only in-scope decisions changed")


def _own_case_fixed(p: Proposal, after: StepOutcome) -> bool:
    """Whether the change did its job on one of the suggestion's own decisions.

    A stored decision is replayed alone, without the run history it had, so a rule about
    history may block it before and after (D-049). It is judged on the rule being changed:
    a narrowed rule must no longer hold it, a new hold must hold it.
    """
    if not after.mismatch:
        return True
    holds = any(v.policy_id == p.rule_id for v in after.violations)
    return not holds if p.template == "narrow" else holds


def _feedback_check(
    p: Proposal, rows: Sequence[dict[str, Any]], base: Engine, cand: Engine, counts: Counter[str]
) -> GateCheck:
    cases = feedback_cases(rows)
    if not cases:
        return GateCheck("feedback", False, "no feedback cases to check")
    own = {f"fb-{i}" for i in p.feedback_ids}
    problems: list[str] = []
    for before, after in _pairs(base, cand, cases):
        run = after.trace.run_id
        if run in own and not _own_case_fixed(p, after):
            problems.append(f"{run} is not {after.trace.expect} after the change")
        elif after.mismatch and not before.mismatch:
            problems.append(f"{run} would get worse")
        if before.decision != after.decision:
            counts[f"{before.decision} -> {after.decision}"] += 1
    if problems:
        return GateCheck("feedback", False, "; ".join(problems[: MAX_NAMED + 1]))
    return GateCheck("feedback", True, f"{len(cases)} cases: the group's own now pass")


def _counterexample_check(rows: Sequence[dict[str, Any]], base: Engine, cand: Engine) -> GateCheck:
    cases = counterexamples(rows, base)
    if not cases:
        return GateCheck(
            "counterexamples", True, "no approved decisions to build counterexamples from"
        )
    changed = [
        after.trace.run_id
        for before, after in _pairs(base, cand, cases)
        if before.decision != after.decision
    ]
    if changed:
        return GateCheck("counterexamples", False, f"changed: {_named(changed)}")
    return GateCheck("counterexamples", True, f"{len(cases)} cases unchanged")


def gate_suggestion(
    proposal: Proposal,
    active: PolicySet,
    traces: list[TraceLine],
    rows: Sequence[dict[str, Any]],
) -> GateResult:
    """Run every gate. Only a failed compile stops the rest (their detail is "not run")."""
    checks: list[GateCheck] = []
    counts: Counter[str] = Counter()
    try:
        candidate = parse_policies(dump_policies(proposal.candidate.policies), "candidate")
        cand_engine = Engine.from_policy_set(candidate)
        base_engine = Engine.from_policy_set(active)
        checks.append(GateCheck("compiles", True, f"{len(candidate.policies)} rules"))
    except PolicyError as exc:
        skipped = [GateCheck(n, False, "not run") for n in CHECKS[1:]]
        return GateResult(False, [GateCheck("compiles", False, str(exc)), *skipped], {})
    changes = diff_policies(active, candidate)
    ids = ", ".join(c.rule_id for c in changes) or "none"
    ok = len(changes) == 1 and changes[0].kind in ("changed", "added")
    checks.append(
        GateCheck(
            "one-rule", ok, f"changes: {ids}" if ok else f"must change one rule, changes: {ids}"
        )
    )
    locked = locked_changes(active, candidate)
    checks.append(
        GateCheck(
            "locked",
            not locked,
            "no locked rule changes" if not locked else f"locked: {', '.join(locked)}",
        )
    )
    if not traces:
        checks.append(GateCheck("traces", False, "no traces to check the rules against"))
    else:
        checks.append(_trace_check(proposal, _pairs(base_engine, cand_engine, traces), counts))
    checks.append(_feedback_check(proposal, rows, base_engine, cand_engine, counts))
    checks.append(_counterexample_check(rows, base_engine, cand_engine))
    return GateResult(all(c.passed for c in checks), checks, dict(counts))
