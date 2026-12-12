import pytest

from veto.assist.doctor import Finding, diagnose, unused_rules
from veto.policy import load_policies
from veto.replay.traces import load_traces

PLANTED = "testdata/fixtures/doctor/planted.yaml"


@pytest.fixture(scope="module")
def findings() -> list[Finding]:
    return diagnose(load_policies(PLANTED), load_traces("testdata/traces"))


def _by(findings: list[Finding], kind: str) -> dict[str, Finding]:
    return {f.policy_id: f for f in findings if f.kind == kind}


def test_a_rule_that_never_fires_is_reported_with_its_call_count(findings: list[Finding]) -> None:
    dead = _by(findings, "never_matched")
    assert "refund-over-9000" in dead
    finding = dead["refund-over-9000"]
    assert finding.evidence["calls"] > 0
    assert "refund-over-9000" in finding.explanation
    assert f"{finding.evidence['calls']} calls" in finding.explanation


def test_a_rule_that_errors_is_reported_with_an_example(findings: list[Finding]) -> None:
    errors = _by(findings, "errors")
    assert set(errors) == {"email-subject-length"}
    finding = errors["email-subject-length"]
    assert finding.evidence["errors"] == 3
    assert finding.evidence["example"]["run_id"]
    assert "email-subject-length" in finding.explanation


def test_a_rule_that_never_changes_a_decision_is_overruled(findings: list[Finding]) -> None:
    overruled = _by(findings, "overruled")
    assert "refund-over-500" in overruled
    assert "refund-amount-cap" not in overruled  # it also fires when amount is missing
    assert "refund-amount-cap" in overruled["refund-over-500"].explanation
    assert "email-subject-length" not in overruled  # its only "fires" are errors


def test_a_rule_whose_tools_have_no_traffic_is_unused_not_dead(findings: list[Finding]) -> None:
    policies = load_policies(PLANTED)
    traces = load_traces("testdata/traces")
    assert unused_rules(policies, traces) == ["delete-account-needs-approval"]
    assert "delete-account-needs-approval" not in _by(findings, "never_matched")


def test_findings_follow_rule_order_and_have_plain_explanations(findings: list[Finding]) -> None:
    order = [p.id for p in load_policies(PLANTED).policies]
    positions = [order.index(f.policy_id) for f in findings]
    assert positions == sorted(positions)
    for f in findings:
        assert f.explanation.endswith(".") and "None" not in f.explanation
        assert f.fix is None or f.kind == "errors"


def test_the_wildcard_rule_counts_every_call_as_traffic() -> None:
    policies = load_policies("policies")
    assert unused_rules(policies, load_traces("testdata/traces")) == []


def test_an_empty_sample_is_an_error() -> None:
    with pytest.raises(ValueError, match="no traces"):
        diagnose(load_policies("policies"), [])
