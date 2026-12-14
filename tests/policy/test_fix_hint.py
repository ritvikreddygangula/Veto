"""`fix:` on a rule: the next step to tell an agent that was stopped."""

import pytest

from veto.policy import PolicyError, parse_policies
from veto.policy.diff import diff_policies
from veto.policy.dump import dump_policies
from veto.policy.models import Fix

BASE = """version: 1
policies:
  - id: needs-lookup
    description: d
    tools: [issue_refund]
    effect: block
    violation: "true"
    message: Look first.
{extra}"""


def load(extra: str = ""):  # type: ignore[no-untyped-def]
    return parse_policies(BASE.format(extra=extra)).policies[0]


def test_a_rule_without_fix_has_none() -> None:
    assert load().fix is None


def test_fix_with_tool_and_hint() -> None:
    p = load("    fix:\n      tool: lookup_order\n      hint: Look up this order first.\n")
    assert p.fix == Fix(tool="lookup_order", hint="Look up this order first.")
    assert p.fix is not None and p.fix.as_dict() == {
        "tool": "lookup_order",
        "hint": "Look up this order first.",
    }


def test_fix_with_only_a_tool_or_only_a_hint() -> None:
    assert load("    fix: {tool: lookup_order}\n").fix == Fix(tool="lookup_order")
    only_hint = load("    fix: {hint: Ask the user for the order id.}\n").fix
    assert only_hint == Fix(hint="Ask the user for the order id.")
    assert only_hint is not None and only_hint.as_dict() == {
        "hint": "Ask the user for the order id."
    }


@pytest.mark.parametrize(
    ("extra", "needle"),
    [
        ("    fix: lookup_order\n", "'fix' must be a mapping"),
        ("    fix: {}\n", "at least one of 'tool' or 'hint'"),
        ("    fix: {tool: lookup_order, how: x}\n", "unknown key 'how'"),
        ("    fix: {tool: 'has space'}\n", "'fix.tool'"),
        ("    fix: {tool: ''}\n", "'fix.tool'"),
        ("    fix: {tool: 5}\n", "'fix.tool'"),
        ("    fix: {hint: ''}\n", "'fix.hint'"),
        ("    fix: {hint: 7}\n", "'fix.hint'"),
        ('    fix: {hint: "line one\\nline two"}\n', "one line"),
        ("    fix: {hint: " + "x" * 301 + "}\n", "300"),
    ],
)
def test_malformed_fix_is_a_clear_error(extra: str, needle: str) -> None:
    with pytest.raises(PolicyError, match=needle):
        load(extra)


def test_dump_then_load_round_trips_and_leaves_plain_rules_alone() -> None:
    with_fix = load("    fix: {tool: lookup_order, hint: Look first.}\n")
    again = parse_policies(dump_policies([with_fix])).policies[0]
    assert again.fix == with_fix.fix
    assert "fix" not in dump_policies([load()])


def test_a_fix_only_change_changes_the_version_and_the_diff() -> None:
    old = parse_policies(BASE.format(extra=""))
    new = parse_policies(BASE.format(extra="    fix: {tool: lookup_order}\n"))
    assert old.version != new.version
    [change] = diff_policies(old, new)
    assert (change.rule_id, change.kind, change.fields) == ("needs-lookup", "changed", ("fix",))
