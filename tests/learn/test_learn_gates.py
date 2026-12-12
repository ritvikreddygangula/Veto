"""The gates a suggestion passes before anyone sees it (D-049)."""

from dataclasses import replace
from typing import Any

from test_learn_propose import RULES, _active, _approvals, _row

from veto.learn.gates import gate_suggestion
from veto.learn.propose import Proposal, propose
from veto.policy import PolicySet, build_policy_set
from veto.replay.traces import TraceLine


def _trace(
    n: int, amount: float, category: str, expect: str, context: dict[str, Any] | None = None
) -> TraceLine:
    return TraceLine(
        "traces.jsonl",
        n,
        f"t{n}",
        1,
        "issue_refund",
        {"amount": amount, "category": category},
        expect,
        None,
        {},
        None,
        "",
        {"claim": {"verified": True}} if context is None else context,
    )


GOOD_TRACES = [
    _trace(1, 50, "damaged", "allow"),  # allowed before and after
    _trace(2, 250, "other", "require_approval"),  # another category stays held
    _trace(3, 250, "damaged", "allow"),  # wrong today, right after: the intended change
    _trace(4, 5000, "damaged", "block"),  # wrong today (held), stays wrong: not new
]


def _proposal(
    rows: list[dict[str, Any]] | None = None, active: PolicySet | None = None
) -> Proposal:
    out = propose(rows or _approvals(), active or _active())
    assert isinstance(out[0], Proposal), out
    return out[0]


def _edit(p: Proposal, violation: str, rule: str = "refund-held") -> Proposal:
    base = _active()
    new = [replace(r, violation=violation) if r.id == rule else r for r in base.policies]
    return replace(p, candidate=build_policy_set(new))


def _names(result: Any) -> dict[str, bool]:
    return {c.name: c.passed for c in result.checks}


def test_the_good_suggestion_passes_every_gate() -> None:
    res = gate_suggestion(_proposal(), _active(), GOOD_TRACES, _approvals())
    assert _names(res) == dict.fromkeys(
        ("compiles", "one-rule", "locked", "traces", "feedback", "counterexamples"), True
    ), res
    assert res.passed
    # three feedback cases and one labeled trace go from held to allowed
    assert res.expected_changes == {"require_approval -> allow": 4}


def test_a_scope_left_too_wide_fails_traces_and_counterexamples() -> None:
    wide = _edit(
        _proposal(),
        "(call.args.amount > 100) && !(has(call.args.amount) && call.args.amount <= 300.0)",
    )
    res = gate_suggestion(wide, _active(), GOOD_TRACES, _approvals())
    names = _names(res)
    assert not res.passed and names["traces"] is False and names["counterexamples"] is False
    traces = next(c for c in res.checks if c.name == "traces")
    assert "traces.jsonl:2" in traces.detail
    cx = next(c for c in res.checks if c.name == "counterexamples")
    assert "other-category" in cx.detail


def test_a_candidate_that_does_not_compile_stops_the_rest() -> None:
    broken = _edit(_proposal(), "has(")
    res = gate_suggestion(broken, _active(), GOOD_TRACES, _approvals())
    names = _names(res)
    assert names["compiles"] is False and not any(names[n] for n in ("traces", "feedback"))
    detail = next(c for c in res.checks if c.name == "traces").detail
    assert detail == "not run"


def test_changing_two_rules_fails_one_rule() -> None:
    p = _proposal()
    two = [replace(r, message="x") if r.id == "refund-cap" else r for r in p.candidate.policies]
    res = gate_suggestion(
        replace(p, candidate=build_policy_set(two)), _active(), GOOD_TRACES, _approvals()
    )
    assert _names(res)["one-rule"] is False and not res.passed


def test_a_locked_rule_fails_the_locked_gate() -> None:
    locked = _active(
        RULES.replace("    message: held\n", "    message: held\n    locked: true\n", 1)
    )
    p = _proposal()
    changed = replace(
        p,
        candidate=build_policy_set(
            [replace(r, violation="false") if r.id == "refund-held" else r for r in locked.policies]
        ),
    )
    res = gate_suggestion(changed, locked, GOOD_TRACES, _approvals())
    assert _names(res)["locked"] is False and not res.passed


def test_a_label_in_scope_is_never_changed_to_fit() -> None:
    traces = [*GOOD_TRACES, _trace(9, 200, "damaged", "require_approval")]
    res = gate_suggestion(_proposal(), _active(), traces, _approvals())
    t = next(c for c in res.checks if c.name == "traces")
    assert not t.passed and "traces.jsonl:9" in t.detail and not res.passed


def test_a_wrong_answer_that_stays_wrong_is_not_new() -> None:
    res = gate_suggestion(
        _proposal(), _active(), [_trace(4, 5000, "damaged", "block")], _approvals()
    )
    assert _names(res)["traces"] is True


def test_the_groups_own_feedback_still_held_fails() -> None:
    p = _proposal()
    unchanged = replace(p, candidate=_active())
    res = gate_suggestion(unchanged, _active(), GOOD_TRACES[:2], _approvals())
    assert _names(res)["feedback"] is False and _names(res)["one-rule"] is False


def test_no_traces_is_a_failure_not_a_pass() -> None:
    res = gate_suggestion(_proposal(), _active(), [], _approvals())
    t = next(c for c in res.checks if c.name == "traces")
    assert not t.passed and "no traces to check the rules against" in t.detail and not res.passed


def test_a_hold_with_no_decision_changes_passes() -> None:
    rows = [_row(i, "denied") for i in (1, 2, 3)]
    p = _proposal(rows)
    traces = [_trace(1, 250, "other", "require_approval"), _trace(2, 50, "other", "allow")]
    res = gate_suggestion(p, _active(), traces, rows)
    assert res.passed and res.expected_changes == {}
    cx = next(c for c in res.checks if c.name == "counterexamples")
    assert "no approved decisions" in cx.detail


def test_a_hold_that_contradicts_a_labeled_trace_fails() -> None:
    rows = [_row(i, "denied") for i in (1, 2, 3)]
    res = gate_suggestion(_proposal(rows), _active(), [_trace(1, 50, "damaged", "allow")], rows)
    assert _names(res)["traces"] is False


NEEDS_ORDER = RULES + (
    "  - id: needs-order\n    description: a refund names its order\n    tools: [issue_refund]\n"
    '    effect: block\n    violation: "!has(call.args.order_id)"\n    message: no order\n'
)


def test_a_case_another_rule_still_blocks_passes_when_its_own_rule_lets_go() -> None:
    # The stored decision had its lookup in the run's history; a replayed case does not, so a
    # rule about history blocks it before and after. The change is judged on its own rule.
    active = _active(NEEDS_ORDER)
    res = gate_suggestion(_proposal(active=active), active, GOOD_TRACES, _approvals())
    assert _names(res)["feedback"] is True, res
    assert res.passed, [c for c in res.checks if not c.passed]


def test_a_case_its_own_rule_still_holds_fails_even_when_another_rule_blocks_it() -> None:
    active = _active(NEEDS_ORDER)
    p = _proposal(active=active)
    same = replace(p, candidate=active)
    res = gate_suggestion(same, active, GOOD_TRACES, _approvals())
    assert _names(res)["feedback"] is False
