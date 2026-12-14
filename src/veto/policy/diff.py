"""What changed between two rule sets, and which locked rules a change would touch."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from veto.policy.models import Policy, PolicySet

_FIELDS = ("description", "tools", "effect", "violation", "message", "on_error", "locked", "fix")


@dataclass(frozen=True, slots=True)
class RuleChange:
    rule_id: str
    kind: Literal["added", "removed", "changed"]
    fields: tuple[str, ...]
    locked: bool  # the old rule was locked


def _differs(old: Policy, new: Policy) -> tuple[str, ...]:
    return tuple(f for f in _FIELDS if getattr(old, f) != getattr(new, f))


def diff_policies(old: PolicySet, new: PolicySet) -> list[RuleChange]:
    """Changes by rule id: removed, then changed, then added, each sorted by id."""
    before = {p.id: p for p in old.policies}
    after = {p.id: p for p in new.policies}
    removed = [
        RuleChange(i, "removed", (), before[i].locked) for i in sorted(before.keys() - after.keys())
    ]
    changed = [
        RuleChange(i, "changed", fields, before[i].locked)
        for i in sorted(before.keys() & after.keys())
        if (fields := _differs(before[i], after[i]))
    ]
    added = [RuleChange(i, "added", (), False) for i in sorted(after.keys() - before.keys())]
    return removed + changed + added


def locked_changes(old: PolicySet, new: PolicySet) -> list[str]:
    """Ids of locked rules in `old` that `new` removes or alters, including un-locking."""
    return sorted(c.rule_id for c in diff_policies(old, new) if c.locked and c.kind != "added")
