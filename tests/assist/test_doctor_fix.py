from dataclasses import replace
from typing import Any

from veto.assist.doctor import diagnose
from veto.policy import Policy, build_policy_set, load_policies
from veto.replay.traces import TraceLine, load_traces


def _fix_for(policy_id: str, policies: Any, traces: Any) -> Any:
    findings = [f for f in diagnose(policies, traces) if f.kind == "errors"]
    return next(f for f in findings if f.policy_id == policy_id)


def test_the_planted_erroring_rule_gets_a_guard_that_changes_nothing() -> None:
    policies = load_policies("testdata/fixtures/doctor/planted.yaml")
    finding = _fix_for("email-subject-length", policies, load_traces("testdata/traces"))
    assert finding.fix is not None
    assert finding.fix.policy.violation == (
        "!has(call.args.subject) || (size(call.args.subject) > 200)"
    )
    assert finding.fix.report.ok and finding.fix.report.changes == []
    errors = [
        v
        for o in finding.fix.report.outcomes
        for v in o.violations
        if v.policy_id == "email-subject-length" and v.error
    ]
    assert errors == []
    assert "guard" in finding.explanation or "fix" in finding.explanation


def _line(step: int, tool: str, args: dict[str, Any], expect: str = "allow") -> TraceLine:
    return TraceLine("f", step, f"r{step}", 1, tool, args, expect, None, {}, None, "")


def _rule(violation: str, on_error: str = "violate") -> Policy:
    return Policy("r", "", ("t",), "block", violation, "m", on_error, "x")  # type: ignore[arg-type]


def test_a_type_error_gets_no_fix_and_says_why() -> None:
    policies = build_policy_set([_rule("call.args.amount > 100.0")])
    traces = [_line(1, "t", {"amount": "50"}, "block"), _line(2, "t", {"amount": 5.0})]
    (finding,) = diagnose(policies, traces)
    assert finding.kind == "errors" and finding.fix is None
    assert "no automatic fix" in finding.explanation.lower()


def test_a_rule_that_ignores_errors_gets_no_fix() -> None:
    policies = build_policy_set([_rule("call.args.amount > 100.0", on_error="ignore")])
    traces = [_line(1, "t", {}), _line(2, "t", {"amount": 500.0}, "block")]
    assert [f.kind for f in diagnose(policies, traces)] == []  # an ignored error leaves no trace


def test_the_field_that_clears_the_error_is_the_one_chosen() -> None:
    policies = build_policy_set([_rule('call.args.note == "x" || call.args.amount > 100.0')])
    traces = [_line(1, "t", {"note": "y"}), _line(2, "t", {"amount": 500.0}, "block")]
    (finding,) = [f for f in diagnose(policies, traces) if f.kind == "errors"]
    assert finding.fix is not None
    # note is missing on step 2 and amount on step 1; a guard on one field cannot clear both
    # without changing a decision, so the gate refuses it.
    assert finding.fix.policy.violation.startswith("!has(call.args.amount) ||")
    assert finding.fix.report.changes == []


def test_a_rule_that_fails_closed_gets_the_not_has_form() -> None:
    # Every call lacks `amount`: the error counts as a violation today. Only the !has form
    # keeps that; a has(...) && ... guard would let the call through.
    policies = build_policy_set([_rule("call.args.amount > 100.0")])
    traces = [_line(1, "t", {}, "block")]
    (finding,) = diagnose(policies, traces)
    assert finding.fix is not None
    assert finding.fix.policy.violation.startswith("!has(call.args.amount) ||")
    assert finding.fix.report.changes == []
    assert replace(finding.fix.policy, source="x").effect == "block"


def test_an_already_guarded_field_is_not_guarded_twice() -> None:
    policies = build_policy_set([_rule("has(call.args.a) && call.args.a > 1 && call.args.b > 2")])
    traces = [_line(1, "t", {"a": 5}, "block")]
    (finding,) = [f for f in diagnose(policies, traces) if f.kind == "errors"]
    assert finding.fix is not None
    assert finding.fix.policy.violation.startswith("!has(call.args.b) ||")
