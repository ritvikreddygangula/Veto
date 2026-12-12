"""Rule health: what a sample of calls says about the rules.

Every finding is evidence from the sample ("in 40 calls"), never a proof about all calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from veto.assist.gate import GateReport
from veto.engine import Engine
from veto.policy import Policy, PolicySet
from veto.replay.runner import StepOutcome, replay_sync
from veto.replay.traces import TraceLine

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


def _errors(p: Policy, outcomes: list[StepOutcome]) -> Finding | None:
    hits = [o for o in outcomes if any(v.policy_id == p.id and v.error for v in o.violations)]
    if not hits:
        return None
    first = hits[0].trace
    example = {"run_id": first.run_id, "step": first.step, "file": first.file, "line": first.line}
    seen = sum(_applies(p, o.trace.tool) for o in outcomes)
    return Finding(
        "errors",
        p.id,
        f"{p.id} hit an error in {_calls(len(hits))} of {seen} it applies to (first: run "
        f"{first.run_id}, step {first.step}). Because it fails closed, those calls were treated "
        "as violations. This usually means an argument the rule reads is missing or has an "
        "unexpected type.",
        {"errors": len(hits), "applies_to": seen, "example": example},
    )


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


def diagnose(policies: PolicySet, traces: list[TraceLine]) -> list[Finding]:
    """Findings for every rule, in rule order, then kind. Raises ValueError on no traces."""
    outcomes = replay_rules(policies, traces)
    findings: list[Finding] = []
    for p in policies.policies:
        for finding in (
            _never_matched(p, outcomes),
            _errors(p, outcomes),
            _overruled(p, policies, outcomes),
        ):
            if finding is not None:
                findings.append(finding)
    findings.sort(key=lambda f: _KINDS.index(f.kind))  # stable: rule order is kept per kind
    order = {p.id: i for i, p in enumerate(policies.policies)}
    findings.sort(key=lambda f: order[f.policy_id])
    return findings
