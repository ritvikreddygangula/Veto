"""Draft a rule from one sentence, and check it before showing it."""

from __future__ import annotations

from dataclasses import dataclass

from veto.assist.gate import GateReport, gate
from veto.assist.templates import (
    TEMPLATES,
    DraftError,
    parse_sentence,
    score,
    validate_values,
)
from veto.policy import Policy, PolicySet, build_policy_set
from veto.replay.traces import TraceLine

__all__ = ["Draft", "DraftError", "draft"]


@dataclass(frozen=True, slots=True)
class Draft:
    template: str
    policy: Policy
    cases: list[TraceLine]
    own_cases: GateReport
    existing: GateReport

    @property
    def ok(self) -> bool:
        """The rule passes its own cases and changes no decision in the existing traces."""
        return self.own_cases.ok and not self.existing.changes


def _pick(sentence: str, name: str | None) -> tuple[str, dict[str, str]]:
    if name is not None:
        known = [t.name for t in TEMPLATES]
        if name not in known:
            raise DraftError(f"unknown template {name!r}; templates: {', '.join(known)}")
        match = parse_sentence(sentence)
        numbers = match.numbers if match is not None and match.template.name == name else {}
        return name, numbers
    match = parse_sentence(sentence)
    if match is not None:
        return match.template.name, match.numbers
    scored = [(score(t, sentence), t) for t in TEMPLATES]
    top = max(s for s, _ in scored)
    tied = [t for s, t in scored if s == top]
    if top > 0 and len(tied) > 1:
        names = " and ".join(t.name for t in tied)
        raise DraftError(f"the sentence fits both {names} equally; choose with --template")
    listing = "; ".join(f"{t.name} (for example {t.example!r})" for t in TEMPLATES)
    raise DraftError(f"no template fits that sentence. Templates: {listing}")


def draft(
    sentence: str,
    values: dict[str, str],
    policies: PolicySet,
    traces: list[TraceLine],
    template: str | None = None,
) -> Draft:
    """Pick a template, check the values, build the rule and its cases, and gate both."""
    name, from_sentence = _pick(sentence, template)
    chosen = next(t for t in TEMPLATES if t.name == name)
    merged = {**from_sentence, **values}
    if "limit" in {f.name for f in chosen.fields} and "limit" not in merged:
        raise DraftError(
            "the sentence has no single number: add --set limit=<number> (for example 500)"
        )
    checked = validate_values(chosen, merged)
    policy = chosen.build(checked)
    if any(p.id == policy.id for p in policies.policies):
        raise DraftError(f"a rule with id {policy.id!r} already exists")
    cases = chosen.cases(checked, policy.id)
    own = gate(build_policy_set([policy]), cases)
    if not own.ok:
        wrong = own.summary.mismatches if own.summary else len(cases)
        raise DraftError(
            f"the drafted rule failed its own cases ({wrong} of {len(cases)}); this is a bug in "
            f"the {name} template, not in your sentence",
            usage=False,
        )
    candidate = build_policy_set([*policies.policies, policy])
    existing = gate(candidate, traces, policies)
    return Draft(name, policy, cases, own, existing)
