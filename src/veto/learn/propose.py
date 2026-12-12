"""Group admin decisions into scopes and fill one of two fixed templates (D-047, D-048).

A suggestion is a diff to one rule. It is only made when enough decisions agree and nothing
contradicts them; every other case is a `Skipped` that says why.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from veto.feedback import _same
from veto.learn.scope import Scope, fact_leaves, scope_clause, scope_matches
from veto.policy import Policy, PolicySet, build_policy_set

MAX_REASON = 300


@dataclass(frozen=True, slots=True)
class Proposal:
    template: Literal["narrow", "hold"]
    tool: str
    rule_id: str
    scope: Scope
    before: str | None  # the rule's old violation (None for a new rule)
    after: str  # its new violation
    candidate: PolicySet
    feedback_ids: list[str]
    reason: str
    intended: Literal["allow", "require_approval"]


@dataclass(frozen=True, slots=True)
class Skipped:
    tool: str
    why: str
    feedback_ids: list[str]


def _learnable(row: dict[str, Any]) -> bool:
    return bool(row.get("learnable", row.get("scope") != "this_call"))


def _ids(rows: Sequence[dict[str, Any]]) -> list[str]:
    return sorted(str(r["feedback_id"]) for r in rows)


def _fingerprint(row: dict[str, Any]) -> tuple[str, str, str]:
    cond = row.get("conditions") or {}
    equals = json.dumps(cond.get("arg_equals") or {}, sort_keys=True)
    maxima = json.dumps(sorted((cond.get("arg_max") or {}).keys()))
    return (row["tool"], equals, maxima)


def _reason(rows: Sequence[dict[str, Any]]) -> str:
    who = sorted({str(r.get("reviewer", "?")) for r in rows})
    seen: list[str] = []
    for r in rows:
        text = str(r.get("reason") or "").strip()[:80]
        if text and text not in seen:
            seen.append(text)
    said = "; ".join(seen)
    return f"{len(rows)} agreeing decisions by {', '.join(who)}: {said}"[:MAX_REASON]


def _scope(rows: Sequence[dict[str, Any]]) -> Scope | str:
    """The scope the agreeing decisions share, or the reason there is none."""
    cond = rows[0].get("conditions") or {}
    maximum: dict[str, float] = {}
    for f in cond.get("arg_max") or {}:
        maximum[f] = min(float(r["conditions"]["arg_max"][f]) for r in rows)
    leaves = [fact_leaves(r.get("context") or {}) for r in rows]
    if any(set(leaf) != set(leaves[0]) for leaf in leaves):
        return "the decisions carried different trusted facts"
    facts = {
        path: value
        for path, value in leaves[0].items()
        if all(_same(leaf[path], value) for leaf in leaves)
    }
    return Scope(
        rows[0]["tool"], equals=dict(cond.get("arg_equals") or {}), maximum=maximum, facts=facts
    )


def _approval_rule(rows: Sequence[dict[str, Any]], active: PolicySet) -> Policy | str:
    common: set[str] | None = None
    for r in rows:
        held = {
            str(v["policy_id"])
            for v in r.get("violations") or []
            if v.get("effect") == "require_approval"
        }
        common = held if common is None else common & held
    if not common:
        return "no approval rule is common to these decisions"
    if len(common) > 1:
        return f"more than one rule held these calls ({', '.join(sorted(common))})"
    (rule_id,) = common
    rule = next((p for p in active.policies if p.id == rule_id), None)
    tool = rows[0]["tool"]
    if rule is None:
        return f"rule {rule_id} is not in the active rules"
    if rule.effect != "require_approval" or ("*" not in rule.tools and tool not in rule.tools):
        return f"rule {rule_id} is not an approval rule for {tool}"
    if rule.locked:
        return f"rule {rule_id} is locked: only a person may change it"
    return rule


def _build(
    outcome: str,
    scope: Scope,
    rows: Sequence[dict[str, Any]],
    active: PolicySet,
) -> Proposal | str:
    try:
        if outcome == "approved":
            rule = _approval_rule(rows, active)
            if isinstance(rule, str):
                return rule
            include_tool = rule.tools != (scope.tool,)
            after = f"({rule.violation}) && !({scope_clause(scope, include_tool=include_tool)})"
            new = replace(rule, violation=after)
            candidate = build_policy_set([new if p.id == rule.id else p for p in active.policies])
            return Proposal(
                "narrow",
                scope.tool,
                rule.id,
                scope,
                rule.violation,
                after,
                candidate,
                _ids(rows),
                _reason(rows),
                "allow",
            )
        clause = scope_clause(scope, include_tool=False)
    except ValueError as exc:
        return f"the scope is not usable ({exc})"
    digest = hashlib.sha256(json.dumps(scope.to_json(), sort_keys=True).encode()).hexdigest()[:8]
    rule_id = f"hold-{scope.tool}-{digest}"
    if any(p.id == rule_id for p in active.policies):
        return f"rule {rule_id} already exists"
    hold = Policy(
        id=rule_id,
        description=f"Calls like this were denied by admins in {len(rows)} decisions (learned).",
        tools=(scope.tool,),
        effect="require_approval",
        violation=clause,
        message=f"Held: admins denied {len(rows)} calls like this.",
        on_error="violate",
        source="learned",
    )
    candidate = build_policy_set([*active.policies, hold])
    return Proposal(
        "hold",
        scope.tool,
        rule_id,
        scope,
        None,
        clause,
        candidate,
        _ids(rows),
        _reason(rows),
        "require_approval",
    )


def propose(
    rows: Sequence[dict[str, Any]], active: PolicySet, *, min_agree: int = 3
) -> list[Proposal | Skipped]:
    """One entry per group of learnable decisions, plus one per tool that has decisions
    without a usable scope."""
    learnable = [r for r in rows if _learnable(r)]
    out: list[Proposal | Skipped] = []
    unscoped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for r in learnable:
        cond = r.get("conditions") or {}
        if cond.get("agent_id") is not None:
            unscoped.setdefault((r["tool"], "agent"), []).append(r)
        elif not cond.get("arg_max") and not cond.get("arg_equals"):
            unscoped.setdefault((r["tool"], "none"), []).append(r)
        else:
            groups.setdefault(_fingerprint(r), []).append(r)
    for (tool, kind), members in sorted(unscoped.items()):
        why = (
            "agent-specific scopes are not supported yet"
            if kind == "agent"
            else "no scope: these decisions name no limit or value to generalize on"
        )
        out.append(Skipped(tool, why, _ids(members)))
    for key in sorted(groups):
        out.append(_group(groups[key], learnable, active, min_agree))
    return out


def _group(
    members: list[dict[str, Any]], everyone: list[dict[str, Any]], active: PolicySet, min_agree: int
) -> Proposal | Skipped:
    tool = members[0]["tool"]
    ids = _ids(members)
    outcomes = {r["outcome"] for r in members}
    if len(outcomes) > 1:
        n_yes = sum(r["outcome"] == "approved" for r in members)
        return Skipped(
            tool, f"conflicting decisions ({n_yes} approved, {len(members) - n_yes} denied)", ids
        )
    if len(members) < min_agree:
        return Skipped(tool, f"needs {min_agree} agreeing decisions, has {len(members)}", ids)
    scope = _scope(members)
    if isinstance(scope, str):
        return Skipped(tool, scope, ids)
    outcome = members[0]["outcome"]
    for other in everyone:
        if (
            other["tool"] == tool
            and other["outcome"] != outcome
            and scope_matches(
                scope, other["tool"], other.get("args") or {}, other.get("context") or {}
            )
        ):
            return Skipped(
                tool, f"conflicts with a {other['outcome']} decision ({other['feedback_id']})", ids
            )
    built = _build(outcome, scope, members, active)
    return Skipped(tool, built, ids) if isinstance(built, str) else built
