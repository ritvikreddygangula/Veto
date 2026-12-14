"""Write policies back to YAML, and build a rule set from a list of policies."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any

import yaml

from veto.policy.models import Policy, PolicySet


class _Dumper(yaml.SafeDumper):
    pass


def _str(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    # A literal block keeps a multi-line text readable; everything else is left to YAML.
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_Dumper.add_representer(str, _str)


def _entry(p: Policy) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": p.id,
        "description": p.description,
        "tools": list(p.tools),
        "effect": p.effect,
        "violation": p.violation,
        "message": p.message,
    }
    if p.on_error != "violate":
        entry["on_error"] = p.on_error
    if p.locked:
        entry["locked"] = True
    if p.fix is not None:
        entry["fix"] = p.fix.as_dict()
    return entry


def policy_to_yaml(p: Policy) -> str:
    """One policy as a list item, indented to sit under `policies:`."""
    text = yaml.dump(
        [_entry(p)],
        Dumper=_Dumper,
        sort_keys=False,
        width=1_000_000,
        allow_unicode=True,
        default_flow_style=None,
    )
    return "".join(f"  {line}" if line.strip() else line for line in text.splitlines(True))


def dump_policies(policies: Sequence[Policy]) -> str:
    return "version: 1\npolicies:\n" + "".join(policy_to_yaml(p) for p in policies)


def build_policy_set(policies: Sequence[Policy]) -> PolicySet:
    """A rule set from policies in memory. Its version hashes the dumped text."""
    digest = hashlib.sha256(dump_policies(policies).encode()).hexdigest()[:12]
    return PolicySet(policies=tuple(policies), version="sha256:" + digest)
