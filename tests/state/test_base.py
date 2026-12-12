from datetime import UTC, datetime, timedelta

from veto.state import CallRecord, RunView, run_state_from, status_for

T0 = datetime(2026, 11, 29, tzinfo=UTC)


def _record(seq: int, tool: str, decision: str, status: str) -> CallRecord:
    return CallRecord(
        call_id=f"call_{seq}",
        run_id="r",
        seq=seq,
        tool=tool,
        args={"n": seq},
        decision=decision,
        violations=[],
        policy_version="sha256:000000000000",
        status=status,
        result={"ok": True} if status == "succeeded" else {},
        idempotency_key=None,
        latency_us=1,
        created_at=T0 + timedelta(seconds=seq),
        reported_at=None,
    )


def test_status_for() -> None:
    assert status_for("block") == "blocked"
    assert status_for("require_approval") == "pending_approval"
    assert status_for("allow") == "allowed"


def test_run_state_from_splits_history_and_attempts() -> None:
    view = RunView(
        run_id="r",
        agent_id="a",
        started_at=T0,
        calls=[
            _record(1, "lookup_order", "allow", "succeeded"),
            _record(2, "issue_refund", "block", "blocked"),
            _record(3, "send_email", "allow", "failed"),
            _record(4, "issue_refund", "require_approval", "pending_approval"),
            _record(5, "lookup_order", "allow", "allowed"),
        ],
    )
    state = run_state_from(view)
    assert state.run_id == "r"
    assert state.started_at == T0
    assert [h.call_id for h in state.history] == ["call_1", "call_3", "call_5"]
    assert [h.status for h in state.history] == ["succeeded", "failed", "allowed"]
    assert state.history[0].result == {"ok": True}
    assert state.history[0].at == T0 + timedelta(seconds=1)
    assert [a.decision for a in state.attempts] == [
        "allow",
        "block",
        "allow",
        "require_approval",
        "allow",
    ]


def test_approved_call_joins_history_and_denied_does_not() -> None:
    view = RunView(
        run_id="r",
        agent_id="a",
        started_at=T0,
        calls=[
            _record(1, "issue_refund", "require_approval", "approved"),
            _record(2, "issue_refund", "require_approval", "denied"),
            _record(3, "issue_refund", "require_approval", "pending_approval"),
        ],
    )
    state = run_state_from(view)
    assert [(h.call_id, h.status) for h in state.history] == [("call_1", "approved")]
    assert [a.decision for a in state.attempts] == ["require_approval"] * 3


def test_a_new_record_has_no_review_yet() -> None:
    rec = _record(1, "t", "require_approval", "pending_approval")
    assert (rec.reviewer, rec.review_reason, rec.reviewed_at) == (None, None, None)
