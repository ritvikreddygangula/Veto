"""Suggest a fix for each group of wrong answers in a replay.

A suggestion changes one rule by ORing in (widen) or ANDing out (narrow) one small clause
built from the arguments seen in your traces. It is kept only if it fixes at least one wrong
answer and turns no right answer wrong. It is a search over a few hundred clauses, not a
model: when nothing small works the answer is "no fix", and that is a normal result.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any, Literal

from veto.assist.doctor import replay_rules
from veto.assist.gate import GateReport, gate
from veto.engine import Engine
from veto.policy import Policy, PolicyError, PolicySet, build_policy_set
from veto.replay.runner import StepOutcome, replay_sync
from veto.replay.traces import TraceLine

_FIELD = re.compile(r"[A-Za-z_]\w*")
_SAFE_STRING = re.compile(r"[ !#-\[\]-~]{1,64}")  # printable ASCII, no quote and no backslash
MAX_NUMBERS = 60
STAGE_TWO = 20
_RANK = {"allow": 0, "require_approval": 1, "block": 2}


@dataclass(frozen=True, slots=True)
class MissGroup:
    tool: str
    expected: str
    got: str
    steps: list[StepOutcome]


@dataclass(frozen=True, slots=True)
class Suggestion:
    group: MissGroup
    policy_id: str
    change: Literal["widen", "narrow"]
    before: str
    after: str
    fixes: int
    group_size: int
    report: GateReport


@dataclass(frozen=True, slots=True)
class NoFix:
    group: MissGroup
    reason: str


def _groups(outcomes: list[StepOutcome]) -> list[MissGroup]:
    found: dict[tuple[str, str, str], list[StepOutcome]] = {}
    for o in outcomes:
        if o.decision != o.trace.expect:
            found.setdefault((o.trace.tool, o.trace.expect, o.decision), []).append(o)
    return [MissGroup(t, e, g, steps) for (t, e, g), steps in found.items()]


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _literal(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def _clauses(group: MissGroup, traces: list[TraceLine]) -> Iterator[tuple[str, int]]:
    """Small conditions on one argument, from values the traces actually contain.

    Each comes with 0 if its number is one of the wrong calls' own values (or 0), else 1:
    a boundary the wrong calls sit on is a smaller guess than one that merely worked.
    """
    steps = [o.trace for o in group.steps]
    fields = sorted({k for t in steps for k in t.args if _FIELD.fullmatch(k)})
    for f in fields:
        arg = f"call.args.{f}"
        yield f"has({arg})", 0
        wanted = [t.args[f] for t in steps if _is_number(t.args.get(f))]
        others = [t.args[f] for t in traces if t.tool == group.tool and _is_number(t.args.get(f))]
        numbers = sorted({float(v) for v in wanted})
        rest = sorted({float(v) for v in others} - set(numbers))
        room = max(MAX_NUMBERS - len(numbers) - 1, 0)
        if len(rest) > room and room:
            rest = [rest[i * len(rest) // room] for i in range(room)]
        for t in sorted({*numbers, *rest[:room], 0.0}) if numbers or rest else []:
            natural = 0 if t in numbers or t == 0.0 else 1
            for op in ("<=", "<", ">=", ">"):
                yield f"has({arg}) && {arg} {op} {_literal(t)}", natural
        for s in sorted({t.args[f] for t in steps if isinstance(t.args.get(f), str)}):
            if _SAFE_STRING.fullmatch(s):
                yield f'has({arg}) && {arg} == "{s}"', 0


def _rules_for(policies: PolicySet, group: MissGroup, effect: str) -> list[Policy]:
    return [
        p
        for p in policies.policies
        if p.effect == effect and ("*" in p.tools or group.tool in p.tools)
    ]


def _swap(policies: PolicySet, new: Policy) -> PolicySet:
    return build_policy_set([new if p.id == new.id else p for p in policies.policies])


def _edit(rule: Policy, clause: str, change: str) -> Policy:
    joiner = f"({rule.violation}) || ({clause})"
    exempt = f"({rule.violation}) && !({clause})"
    return replace(rule, violation=joiner if change == "widen" else exempt)


def _key(o: StepOutcome) -> tuple[str, int]:
    return (o.trace.file, o.trace.line)


def suggest(
    policies: PolicySet, traces: list[TraceLine], *, max_candidates: int = 2000
) -> list[Suggestion | NoFix]:
    """One entry per group of wrong answers (same tool, expected and got), in trace order."""
    base = replay_rules(policies, traces)
    results: list[Suggestion | NoFix] = []
    for group in _groups(base):
        results.append(_for_group(policies, traces, base, group, max_candidates))
    return results


def _mode(group: MissGroup) -> tuple[Literal["widen", "narrow"], str] | str:
    """How to fix a group: (change, effect of the rule to edit), or the reason there is none."""
    if _RANK[group.expected] > _RANK[group.got]:
        return "widen", group.expected
    if group.expected == "allow" and group.got == "require_approval":
        return "narrow", "require_approval"
    return (
        "a block rule causes this; loosening it is your decision. Check the label first, "
        "then edit the rule yourself."
    )


def _for_group(
    policies: PolicySet,
    traces: list[TraceLine],
    base: list[StepOutcome],
    group: MissGroup,
    max_candidates: int,
) -> Suggestion | NoFix:
    mode = _mode(group)
    if isinstance(mode, str):
        return NoFix(group, mode)
    change, effect = mode
    rules = _rules_for(policies, group, effect)
    if not rules:
        return NoFix(
            group,
            f"no {effect} rule applies to {group.tool}, so there is nothing to change; "
            "add one (try `veto rules draft`).",
        )
    runs = {(o.trace.file, o.trace.run_id) for o in group.steps}
    sub = [t for t in traces if (t.file, t.run_id) in runs]
    base_by = {_key(o): o for o in base}
    group_keys = {_key(o) for o in group.steps}

    def score(outcomes: list[StepOutcome]) -> tuple[int, int]:
        fixed = sum(not o.mismatch for o in outcomes if _key(o) in group_keys)
        broken = sum(o.mismatch and not base_by[_key(o)].mismatch for o in outcomes)
        return fixed, broken

    survivors: list[tuple[int, int, int, Policy, str]] = []
    tried = 0
    capped = False
    clauses = list(_clauses(group, traces))
    for rule in rules:
        for clause, natural in clauses:
            if tried >= max_candidates:
                capped = True
                break
            tried += 1
            candidate = _edit(rule, clause, change)
            try:
                engine = Engine.from_policy_set(_swap(policies, candidate))
            except PolicyError:
                continue
            fixed, broken = score(replay_sync(engine, sub))
            if fixed >= 1 and broken == 0:
                survivors.append(
                    (-fixed, natural, len(candidate.violation), candidate, rule.violation)
                )
        if capped:
            break
    survivors.sort(key=lambda s: s[:3])
    for *_, candidate, before in survivors[:STAGE_TWO]:
        report = gate(_swap(policies, candidate), traces, baseline_outcomes=base)
        if report.compile_error is not None:
            continue
        fixed, broken = score(report.outcomes)
        if fixed >= 1 and broken == 0:
            return Suggestion(
                group,
                candidate.id,
                change,
                before,
                candidate.violation,
                fixed,
                len(group.steps),
                report,
            )
    if capped:
        return NoFix(group, f"stopped after {tried} candidates without finding a fix.")
    return NoFix(
        group,
        "no single clause on the arguments in your traces fixes these without breaking "
        "another labeled call.",
    )
