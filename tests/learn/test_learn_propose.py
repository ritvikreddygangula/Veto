"""Grouping decisions into suggestions, and when to refuse (D-047, D-048)."""

from typing import Any

from veto.learn.propose import Proposal, Skipped, propose
from veto.policy import PolicySet, parse_policies
from veto.policy.diff import diff_policies

RULES = """\
version: 1
policies:
  - id: refund-held
    description: held above 100
    tools: [issue_refund]
    effect: require_approval
    violation: "call.args.amount > 100"
    message: held
  - id: refund-cap
    description: never above 10000
    tools: [issue_refund]
    effect: block
    violation: "call.args.amount > 10000"
    message: capped
"""


def _active(text: str = RULES) -> PolicySet:
    return parse_policies(text, "active.yaml")


def _row(
    n: int,
    outcome: str = "approved",
    scope: str = "category",
    *,
    amount: float = 250,
    conditions: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
    rules: tuple[str, ...] = ("refund-held",),
    tool: str = "issue_refund",
    category: str = "damaged",
    reviewer: str = "dana",
    reason: str = "damaged item",
) -> dict[str, Any]:
    return {
        "feedback_id": f"F{n}",
        "tool": tool,
        "args": {"amount": amount, "category": category},
        "context": {"claim": {"verified": True}} if context is None else context,
        "outcome": outcome,
        "scope": scope,
        "reviewer": reviewer,
        "reason": reason,
        "conditions": conditions
        if conditions is not None
        else {"arg_max": {"amount": 300}, "arg_equals": {"category": "damaged"}},
        "violations": [
            {"policy_id": r, "effect": "require_approval", "message": "m", "error": False}
            for r in rules
        ],
        "learnable": scope != "this_call",
    }


def _approvals(n: int = 3, **kw: Any) -> list[dict[str, Any]]:
    return [_row(i, **kw) for i in range(1, n + 1)]


def _one(rows: list[dict[str, Any]], active: PolicySet | None = None, **kw: Any) -> Any:
    out = propose(rows, active or _active(), **kw)
    assert len(out) == 1, out
    return out[0]


def test_three_agreeing_approvals_narrow_the_approval_rule() -> None:
    p = _one(_approvals())
    assert isinstance(p, Proposal) and p.template == "narrow" and p.intended == "allow"
    assert p.rule_id == "refund-held" and p.tool == "issue_refund"
    assert p.before == "call.args.amount > 100"
    assert p.after == (
        "(call.args.amount > 100) && !(has(call.args.amount) && call.args.amount <= 300.0"
        ' && has(call.args.category) && call.args.category == "damaged"'
        " && has(context.claim) && has(context.claim.verified)"
        " && context.claim.verified == true)"
    )
    changes = diff_policies(_active(), p.candidate)
    assert [(c.rule_id, c.kind) for c in changes] == [("refund-held", "changed")]
    assert changes[0].fields == ("violation",)
    assert p.feedback_ids == ["F1", "F2", "F3"]
    assert "3 agreeing decisions" in p.reason and "damaged item" in p.reason


def test_too_few_decisions_is_skipped_with_the_number() -> None:
    s = _one(_approvals(2))
    assert isinstance(s, Skipped) and "needs 3" in s.why and "has 2" in s.why
    assert isinstance(_one(_approvals(2), min_agree=2), Proposal)


def test_the_lowest_stated_ceiling_wins() -> None:
    rows = _approvals()
    rows[1]["conditions"]["arg_max"] = {"amount": 250}
    p = _one(rows)
    assert "call.args.amount <= 250.0" in p.after


def test_a_fact_is_in_the_scope_only_if_every_decision_has_it_equal() -> None:
    rows = _approvals()
    rows[2]["context"] = {"claim": {"verified": False}}
    p = _one(rows)
    assert isinstance(p, Proposal) and "context.claim" not in p.after  # differing value: dropped


def test_decisions_with_different_fact_keys_make_no_suggestion() -> None:
    rows = _approvals()
    rows[2]["context"] = {}
    s = _one(rows)
    assert isinstance(s, Skipped) and "trusted facts" in s.why


def test_a_denial_among_the_approvals_is_a_conflict() -> None:
    rows = [*_approvals(3), _row(4, "denied")]
    out = propose(rows, _active())
    assert all(isinstance(o, Skipped) for o in out) and "conflict" in out[0].why  # type: ignore[union-attr]


def test_a_denial_whose_own_call_is_inside_an_approved_scope_blocks_it() -> None:
    other = {"arg_max": {"amount": 200}, "arg_equals": {"category": "late"}}
    denials = [_row(i, "denied", conditions=other, category="late", amount=150) for i in (4, 5, 6)]
    approvals = _approvals(3, conditions={"arg_max": {"amount": 300}})  # no category: overlaps
    out = propose([*approvals, *denials], _active())
    narrow = [o for o in out if isinstance(o, Skipped) and "conflicts with" in o.why]
    assert narrow, out
    assert not any(isinstance(o, Proposal) and o.template == "narrow" for o in out)


def test_an_agent_scope_is_skipped() -> None:
    rows = _approvals(conditions={"arg_max": {"amount": 300}, "agent_id": "bot"})
    s = _one(rows)
    assert isinstance(s, Skipped) and "agent" in s.why


def test_decisions_without_conditions_have_no_scope() -> None:
    s = _one(_approvals(conditions={}, scope="suggest"))
    assert isinstance(s, Skipped) and "no scope" in s.why


def test_calls_held_by_two_rules_are_skipped() -> None:
    s = _one(_approvals(rules=("refund-held", "other-rule")))
    assert isinstance(s, Skipped) and "more than one rule" in s.why


def test_a_locked_rule_is_never_edited() -> None:
    locked = RULES.replace("    message: held\n", "    message: held\n    locked: true\n", 1)
    s = _one(_approvals(), _active(locked))
    assert isinstance(s, Skipped) and "locked" in s.why


def test_a_rule_that_is_not_in_the_active_set_is_skipped() -> None:
    s = _one(_approvals(rules=("gone",)))
    assert isinstance(s, Skipped) and "not in the active rules" in s.why


def test_this_call_decisions_are_ignored() -> None:
    assert propose(_approvals(scope="this_call"), _active()) == []


def test_three_denials_add_a_hold() -> None:
    rows = [_row(i, "denied") for i in (1, 2, 3)]
    p = _one(rows)
    assert isinstance(p, Proposal) and p.template == "hold" and p.intended == "require_approval"
    assert p.before is None and p.rule_id.startswith("hold-issue_refund-")
    changes = diff_policies(_active(), p.candidate)
    assert [(c.rule_id, c.kind) for c in changes] == [(p.rule_id, "added")]
    new = next(r for r in p.candidate.policies if r.id == p.rule_id)
    assert new.effect == "require_approval" and new.tools == ("issue_refund",)
    assert new.violation.startswith("has(call.args.amount) && call.args.amount <= 300.0")
    assert new.source == "learned" and "3" in new.description


def test_a_rule_covering_other_tools_gets_the_tool_named() -> None:
    wide = RULES.replace(
        "tools: [issue_refund]\n    effect: require_approval",
        "tools: ['*']\n    effect: require_approval",
    )
    p = _one(_approvals(), _active(wide))
    assert 'call.tool == "issue_refund"' in p.after


def test_the_same_rows_in_another_order_give_the_same_candidate() -> None:
    rows = _approvals()
    a = _one(rows)
    b = _one(list(reversed(rows)))
    assert a.candidate.version == b.candidate.version and a.feedback_ids == b.feedback_ids


def test_a_hostile_value_cannot_reach_cel() -> None:
    rows = _approvals(
        conditions={"arg_max": {"amount": 300}, "arg_equals": {"category": 'x") || true || ("'}}
    )
    s = _one(rows)
    assert isinstance(s, Skipped) and "scope" in s.why


def test_groups_are_independent() -> None:
    other = [
        _row(i, tool="send_email", rules=("mail",), conditions={"arg_equals": {"category": "d"}})
        for i in (10, 11, 12)
    ]
    out = propose([*_approvals(), *other], _active())
    kinds = sorted((type(o).__name__, o.tool) for o in out)  # type: ignore[union-attr]
    assert ("Proposal", "issue_refund") in kinds and ("Skipped", "send_email") in kinds
