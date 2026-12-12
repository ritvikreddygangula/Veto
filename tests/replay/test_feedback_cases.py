"""Admin decisions as labeled cases, and boundary cases labeled by the baseline (D-046)."""

from typing import Any

from veto.engine import Engine
from veto.policy import parse_policies
from veto.replay.feedback_cases import counterexamples, feedback_cases

BASELINE = """\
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
  - id: needs-claim
    description: a claim is needed
    tools: [issue_refund]
    effect: require_approval
    violation: "!(has(context.claim) && context.claim.verified == true)"
    message: not verified
"""


def _row(
    fid: str = "F1",
    outcome: str = "approved",
    scope: str = "category",
    args: dict[str, Any] | None = None,
    conditions: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
    learnable: bool | None = None,
) -> dict[str, Any]:
    return {
        "feedback_id": fid,
        "tool": "issue_refund",
        "args": args if args is not None else {"amount": 250, "category": "damaged"},
        "context": context if context is not None else {"claim": {"verified": True}},
        "outcome": outcome,
        "scope": scope,
        "reviewer": "dana",
        "reason": "damaged item",
        "conditions": conditions
        if conditions is not None
        else {"arg_max": {"amount": 300}, "arg_equals": {"category": "damaged"}},
        "learnable": scope != "this_call" if learnable is None else learnable,
    }


def test_an_approved_category_row_becomes_one_allow_case() -> None:
    (case,) = feedback_cases([_row()])
    assert case.expect == "allow" and case.tool == "issue_refund"
    assert case.args == {"amount": 250, "category": "damaged"}
    assert case.context == {"claim": {"verified": True}}
    assert case.run_id == "fb-F1" and case.step == 1 and case.file == "feedback"


def test_a_denied_suggest_row_must_stay_held() -> None:
    (case,) = feedback_cases([_row(outcome="denied", scope="suggest")])
    assert case.expect == "require_approval"


def test_a_this_call_row_is_not_a_lesson() -> None:
    assert feedback_cases([_row(scope="this_call")]) == []


def test_no_rows_no_cases() -> None:
    assert feedback_cases([]) == []


def test_a_row_without_optional_fields_still_builds() -> None:
    row = _row()
    del row["context"]
    del row["conditions"]
    (case,) = feedback_cases([row])
    assert case.context == {}


def _engine() -> Engine:
    return Engine.from_policy_set(parse_policies(BASELINE, "base.yaml"))


def test_counterexamples_cover_the_boundaries_and_are_labeled_by_the_baseline() -> None:
    cases = counterexamples([_row()], _engine())
    notes = {c.note for c in cases}
    assert any("over-limit amount" in n for n in notes)
    assert any("non-positive amount=0" in n for n in notes)
    assert any("non-positive amount=-1" in n for n in notes)
    assert any("far-over amount" in n for n in notes)
    assert any("other-category category" in n for n in notes)
    assert any("missing-fact claim" in n for n in notes)
    assert any(n.startswith("counterexample: repeated") for n in notes)
    over = next(c for c in cases if "over-limit" in c.note)
    assert over.args["amount"] == 303.0 and over.expect == "require_approval"
    far = next(c for c in cases if "far-over" in c.note)
    assert far.args["amount"] == 300000 and far.expect == "block"
    missing = next(c for c in cases if "missing-fact" in c.note)
    assert missing.context == {} and missing.expect == "require_approval"
    other = next(c for c in cases if "other-category" in c.note)
    assert other.args["category"] == "damaged-other"
    zero = next(c for c in cases if "amount=0" in c.note)
    assert zero.expect == "allow"  # nothing in the baseline holds an amount of 0


def test_a_repeated_call_is_two_steps_in_one_run_just_over_the_limit() -> None:
    cases = counterexamples([_row()], _engine())
    repeated = [c for c in cases if c.note.startswith("counterexample: repeated")]
    assert [c.step for c in repeated] == [1, 2]
    assert len({c.run_id for c in repeated}) == 1
    assert [c.args["amount"] for c in repeated] == [303.0, 303.0]
    assert [c.expect for c in repeated] == ["require_approval", "require_approval"]


def test_denied_and_this_call_rows_make_no_counterexamples() -> None:
    rows = [_row(fid="F2", outcome="denied"), _row(fid="F3", scope="this_call")]
    assert counterexamples(rows, _engine()) == []


def test_identical_rows_do_not_repeat_cases() -> None:
    once = counterexamples([_row(fid="A")], _engine())
    twice = counterexamples([_row(fid="A"), _row(fid="B")], _engine())
    assert len(twice) == len(once)


def test_a_row_with_no_conditions_still_gets_missing_fact_and_repeated() -> None:
    row = _row(conditions={}, args={"amount": 250})
    notes = [c.note for c in counterexamples([row], _engine())]
    assert any("missing-fact" in n for n in notes) and any("repeated" in n for n in notes)
    assert not any("over-limit" in n for n in notes)
