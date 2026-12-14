"""A violation carries its rule's `fix`; a rule that errored does not."""

from datetime import UTC, datetime

from veto.engine import Call, Engine, RunState
from veto.policy import parse_policies

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

RULES = """version: 1
policies:
  - id: needs-lookup
    tools: [issue_refund]
    effect: block
    violation: "true"
    message: Look first.
    fix: {tool: lookup_order, hint: Look up this order first.}
  - id: plain
    tools: [issue_refund]
    effect: block
    violation: "true"
    message: Plain.
  - id: erroring
    tools: [issue_refund]
    effect: block
    violation: "call.args.missing_field > 1"
    message: Broke.
    fix: {tool: lookup_order}
"""


def _decide(rules: str = RULES) -> dict[str, object]:
    engine = Engine.from_policy_set(parse_policies(rules))
    call = Call("r", "agent", "issue_refund", {"amount": 5})
    decision = engine.evaluate(call, RunState("r", T0, [], []), T0)
    return {v.policy_id: v for v in decision.violations}


def test_a_violation_carries_the_rules_fix() -> None:
    v = _decide()["needs-lookup"]
    assert v.fix == {"tool": "lookup_order", "hint": "Look up this order first."}  # type: ignore[attr-defined]


def test_a_rule_without_a_fix_has_none() -> None:
    assert _decide()["plain"].fix is None  # type: ignore[attr-defined]


def test_an_errored_rule_carries_no_fix() -> None:
    v = _decide()["erroring"]
    assert v.error is True and v.fix is None  # type: ignore[attr-defined]
