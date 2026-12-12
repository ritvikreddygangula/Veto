"""Rule health: what a sample of calls says about the rules.

Every finding is evidence from the sample ("in 40 calls"), never a proof about all calls.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Literal

from veto.assist.gate import GateReport, gate
from veto.engine import Engine
from veto.policy import Policy, PolicySet, build_policy_set
from veto.replay.runner import StepOutcome, replay_sync
from veto.replay.traces import TraceLine
from veto.state.base import CallRecord

Kind = Literal["never_matched", "errors", "overruled", "always_approved"]
_KINDS: tuple[Kind, ...] = ("never_matched", "errors", "overruled", "always_approved")
_STRENGTH = {"warn": 0, "require_approval": 1, "block": 2}


@dataclass(frozen=True, slots=True)
class Fix:
    """A rewritten rule and the gate's verdict on it."""

    policy: Policy
    report: GateReport


@dataclass(frozen=True, slots=True)
class Finding:
    kind: Kind
    policy_id: str
    explanation: str
    evidence: dict[str, Any]
    fix: Fix | None = None


def _applies(policy: Policy, tool: str) -> bool:
    return "*" in policy.tools or tool in policy.tools


def _calls(n: int) -> str:
    return f"{n} call" if n == 1 else f"{n} calls"


def replay_rules(policies: PolicySet, traces: list[TraceLine]) -> list[StepOutcome]:
    if not traces:
        raise ValueError("no traces to check the rules against")
    return replay_sync(Engine.from_policy_set(policies), traces)


def unused_rules(policies: PolicySet, traces: list[TraceLine]) -> list[str]:
    """Rules none of whose tools appear in the sample: no traffic, so nothing to say."""
    tools = {t.tool for t in traces}
    return [p.id for p in policies.policies if not any(_applies(p, t) for t in tools)]


def _never_matched(p: Policy, outcomes: list[StepOutcome]) -> Finding | None:
    seen = [o for o in outcomes if _applies(p, o.trace.tool)]
    if not seen or any(v.policy_id == p.id for o in seen for v in o.violations):
        return None
    where = "any call" if "*" in p.tools else f"calls to {', '.join(p.tools)}"
    return Finding(
        "never_matched",
        p.id,
        f"{p.id} never fired in {_calls(len(seen))} ({where}). Either nothing in this sample "
        "breaks it, or its condition can never be true.",
        {"calls": len(seen)},
    )


def _errors(
    p: Policy, policies: PolicySet, traces: list[TraceLine], outcomes: list[StepOutcome]
) -> Finding | None:
    hits = [o for o in outcomes if any(v.policy_id == p.id and v.error for v in o.violations)]
    if not hits:
        return None
    first = hits[0].trace
    example = {"run_id": first.run_id, "step": first.step, "file": first.file, "line": first.line}
    seen = sum(_applies(p, o.trace.tool) for o in outcomes)
    fix = _guard_fix(p, policies, traces, outcomes)
    return Finding(
        "errors",
        p.id,
        f"{p.id} hit an error in {_calls(len(hits))} of {seen} it applies to (first: run "
        f"{first.run_id}, step {first.step}). Because it fails closed, those calls were treated "
        "as violations. This usually means an argument the rule reads is missing or has an "
        "unexpected type." + (_FIXED if fix else _NO_FIX),
        {"errors": len(hits), "applies_to": seen, "example": example},
        fix,
    )


_ARG = re.compile(r"call\.args\.([A-Za-z_]\w*)")
_NO_FIX = (
    " No automatic fix: checking that the argument exists does not clear it, so look at the "
    "type of the value the rule reads."
)
_FIXED = (
    " Adding a check that the argument exists keeps every decision the same and removes the "
    "error; the fixed rule is below."
)


def _unguarded_fields(violation: str) -> list[str]:
    """Arguments the expression reads, in order of first use, except those it checks with has()."""
    guarded = set(re.findall(r"has\(\s*call\.args\.([A-Za-z_]\w*)", violation))
    fields: list[str] = []
    for name in _ARG.findall(violation):
        if name not in guarded and name not in fields:
            fields.append(name)
    return fields


def _guard_fix(
    p: Policy, policies: PolicySet, traces: list[TraceLine], outcomes: list[StepOutcome]
) -> Fix | None:
    """`!has(call.args.X) || (<rule>)`: the same decisions with the error made explicit.

    Only for on_error: violate, where the error already counted as a violation. The first guard
    that compiles, changes no decision and leaves no error wins.
    """
    if p.on_error != "violate":
        return None
    for name in _unguarded_fields(p.violation):
        candidate = replace(p, violation=f"!has(call.args.{name}) || ({p.violation})")
        rules = build_policy_set([candidate if q.id == p.id else q for q in policies.policies])
        report = gate(rules, traces, baseline_outcomes=outcomes)
        still_errors = any(
            v.policy_id == p.id and v.error for o in report.outcomes for v in o.violations
        )
        if report.compile_error is None and not report.changes and not still_errors:
            return Fix(candidate, report)
    return None


def _overruled(p: Policy, policies: PolicySet, outcomes: list[StepOutcome]) -> Finding | None:
    if p.effect not in ("block", "require_approval"):
        return None
    mine = _STRENGTH[p.effect]
    # Only real violations count: an error is the rule failing, not the rule deciding.
    fired = [o for o in outcomes if any(v.policy_id == p.id and not v.error for v in o.violations)]
    if not fired:
        return None
    covering: dict[str, int] = {}
    for o in fired:
        others = [
            v.policy_id for v in o.violations if v.policy_id != p.id and _STRENGTH[v.effect] >= mine
        ]
        if not others:
            return None
        covering[others[0]] = covering.get(others[0], 0) + 1
    names = ", ".join(sorted(covering))
    return Finding(
        "overruled",
        p.id,
        f"{p.id} fired in {_calls(len(fired))}, and every time {names} also fired with an "
        "equal or stronger effect, so it never changed a decision here.",
        {"fired": len(fired), "covered_by": covering},
    )


def _always_approved(
    p: Policy, stored: list[CallRecord], min_decisions: int, approve_rate: float
) -> Finding | None:
    if p.effect != "require_approval":
        return None
    decided = [
        c
        for c in stored
        if any(v.policy_id == p.id for v in c.violations)
        and (c.status in ("approved", "denied") or c.reviewer is not None)
    ]
    approved = sum(c.status != "denied" for c in decided)
    if len(decided) < min_decisions or approved / len(decided) < approve_rate:
        return None
    return Finding(
        "always_approved",
        p.id,
        f"{p.id} held {_calls(len(decided))} for a person, and {approved} of {len(decided)} "
        "were approved. The rule may be broader than it needs to be: look at what the "
        "approved calls have in common.",
        {"approved": approved, "denied": len(decided) - approved, "decided": len(decided)},
    )


def diagnose(
    policies: PolicySet,
    traces: list[TraceLine],
    *,
    stored: list[CallRecord] | None = None,
    min_decisions: int = 10,
    approve_rate: float = 0.9,
) -> list[Finding]:
    """Findings for every rule, in rule order, then kind. Raises ValueError on no traces.

    `stored` (calls read from a store) adds the always-approved check: a require_approval rule
    with at least `min_decisions` person decisions and an approve share of `approve_rate`.
    """
    outcomes = replay_rules(policies, traces)
    findings: list[Finding] = []
    for p in policies.policies:
        for finding in (
            _never_matched(p, outcomes),
            _errors(p, policies, traces, outcomes),
            _overruled(p, policies, outcomes),
            _always_approved(p, stored, min_decisions, approve_rate) if stored else None,
        ):
            if finding is not None:
                findings.append(finding)
    findings.sort(key=lambda f: _KINDS.index(f.kind))  # stable: rule order is kept per kind
    order = {p.id: i for i, p in enumerate(policies.policies)}
    findings.sort(key=lambda f: order[f.policy_id])
    return findings
