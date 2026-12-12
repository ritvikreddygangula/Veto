from datetime import UTC, datetime, timedelta

from veto.assist.doctor import diagnose
from veto.assist.sample import stored_sample
from veto.engine import Violation
from veto.policy import load_policies
from veto.replay.traces import TraceLine, load_traces
from veto.state.base import CallRecord

T0 = datetime(2026, 12, 1, tzinfo=UTC)
HELD = Violation(
    "refund-large-needs-approval",
    "require_approval",
    "Refund above 100.0 requires approval.",
    False,
)


def _call(n: int, status: str, reviewer: str | None, *, run: str | None = None) -> CallRecord:
    return CallRecord(
        call_id=f"call_{n}",
        run_id=run or f"run{n}",
        seq=1,
        tool="issue_refund",
        args={"order_id": f"A-{n}", "amount": 250.0},
        decision="require_approval",
        violations=[HELD],
        policy_version="v",
        status=status,
        result={"refund_id": f"R{n}"} if status == "succeeded" else {},
        idempotency_key=None,
        latency_us=1,
        created_at=T0 + timedelta(minutes=n),
        reported_at=None,
        reviewer=reviewer,
        review_reason="",
        reviewed_at=None if reviewer is None else T0,
    )


def _approved(count: int) -> list[CallRecord]:
    # Half are still shown as succeeded: a reviewer is set once a person decided.
    return [_call(i, "approved" if i % 2 else "succeeded", "dana") for i in range(count)]


def _kinds(stored: list[CallRecord]) -> set[tuple[str, str]]:
    traces = stored_sample(stored) + load_traces("testdata/traces")
    findings = diagnose(load_policies("policies"), traces, stored=stored)
    return {(f.kind, f.policy_id) for f in findings}


def test_stored_calls_become_trace_lines() -> None:
    (line,) = stored_sample([_call(7, "succeeded", "dana")])
    assert isinstance(line, TraceLine)
    assert (line.file, line.run_id, line.step, line.tool) == ("store", "run7", 1, "issue_refund")
    assert (line.expect, line.result, line.at) == (
        "require_approval",
        {"refund_id": "R7"},
        T0 + timedelta(minutes=7),
    )
    assert line.args == {"order_id": "A-7", "amount": 250.0}


def test_nearly_always_approved_is_reported_with_counts() -> None:
    stored = [*_approved(12), _call(99, "denied", "dana")]
    traces = stored_sample(stored) + load_traces("testdata/traces")
    findings = diagnose(load_policies("policies"), traces, stored=stored)
    (finding,) = [f for f in findings if f.kind == "always_approved"]
    assert finding.policy_id == "refund-large-needs-approval"
    assert finding.evidence == {"approved": 12, "denied": 1, "decided": 13}
    assert "12 of 13" in finding.explanation
    assert "weaken" not in finding.explanation and finding.fix is None


def test_too_few_decisions_report_nothing() -> None:
    assert ("always_approved", "refund-large-needs-approval") not in _kinds(_approved(9))


def test_a_mixed_record_reports_nothing() -> None:
    stored = [*_approved(8), *[_call(50 + i, "denied", "dana") for i in range(3)]]
    assert ("always_approved", "refund-large-needs-approval") not in _kinds(stored)


def test_exactly_ten_decisions_at_exactly_ninety_percent_is_reported() -> None:
    stored = [*_approved(9), _call(90, "denied", "dana")]
    assert ("always_approved", "refund-large-needs-approval") in _kinds(stored)


def test_pending_calls_do_not_count_as_decisions() -> None:
    stored = [*_approved(9), *[_call(70 + i, "pending_approval", None) for i in range(5)]]
    assert ("always_approved", "refund-large-needs-approval") not in _kinds(stored)


def test_the_thresholds_are_parameters() -> None:
    stored = _approved(4)
    traces = stored_sample(stored) + load_traces("testdata/traces")
    findings = diagnose(load_policies("policies"), traces, stored=stored, min_decisions=3)
    assert any(f.kind == "always_approved" for f in findings)
