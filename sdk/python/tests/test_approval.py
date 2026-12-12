"""Waiting for a person: Run.wait_for_approval and @run.guard(wait_for_approval=...)."""

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fakes import FakeServer, raise_, respond, status_response, violation

from veto_guard import ApprovalRequired, Veto, VetoBlocked, VetoRequestError, VetoUnavailable

MakeVeto = Callable[..., Veto]
HELD = violation(
    "refund-large-needs-approval", "Refund above 100.0 requires approval.", "require_approval"
)


class Clock:
    """Time that only moves when the SDK sleeps, so tests never wait."""

    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def veto(make_veto: MakeVeto, clock: Clock) -> Veto:
    v = make_veto()
    v._sleep, v._now = clock.sleep, clock.now
    return v


def _held(server: FakeServer) -> None:
    server.checks = [respond("require_approval", violations=[HELD])]


def test_wait_returns_approved_after_a_few_polls(
    server: FakeServer, veto: Veto, clock: Clock
) -> None:
    server.statuses = [
        status_response("pending_approval"),
        status_response("pending_approval"),
        status_response("approved", "ok"),
    ]
    assert veto.run("r").wait_for_approval("call_1", timeout=30, poll_interval=0.5) == "approved"
    assert clock.sleeps == [0.5, 0.5]
    assert [r.url.path for r in server.requests] == ["/v1/calls/call_1"] * 3
    assert all(r.method == "GET" for r in server.requests)


def test_wait_returns_denied(server: FakeServer, veto: Veto) -> None:
    server.statuses = [status_response("denied", "no")]
    assert veto.run("r").wait_for_approval("call_1") == "denied"


def test_wait_times_out_as_pending(server: FakeServer, veto: Veto, clock: Clock) -> None:
    server.statuses = [status_response("pending_approval")]
    assert veto.run("r").wait_for_approval("call_1", timeout=2, poll_interval=0.5) == "pending"
    assert clock.t == 2.0
    assert len(server.requests) == 5


def test_a_poll_never_sleeps_past_the_deadline(
    server: FakeServer, veto: Veto, clock: Clock
) -> None:
    server.statuses = [status_response("pending_approval")]
    veto.run("r").wait_for_approval("call_1", timeout=1, poll_interval=0.75)
    assert clock.sleeps == [0.75, 0.25]


def test_zero_timeout_polls_once(server: FakeServer, veto: Veto, clock: Clock) -> None:
    server.statuses = [status_response("pending_approval")]
    assert veto.run("r").wait_for_approval("call_1", timeout=0) == "pending"
    assert len(server.requests) == 1 and clock.sleeps == []


@pytest.mark.parametrize("status", ["allowed", "blocked", "succeeded", "mystery"])
def test_a_call_that_is_not_held_is_not_waited_on(
    server: FakeServer, veto: Veto, status: str
) -> None:
    server.statuses = [status_response(status)]
    with pytest.raises(VetoUnavailable, match="unexpected"):
        veto.run("r").wait_for_approval("call_1")


def test_a_malformed_status_answer_is_unavailable(server: FakeServer, veto: Veto) -> None:
    server.statuses = [httpx.Response(200, json={"nope": 1})]
    with pytest.raises(VetoUnavailable):
        veto.run("r").wait_for_approval("call_1")


def test_unknown_call_raises_request_error(server: FakeServer, veto: Veto) -> None:
    body = {"error": {"code": "not_found", "message": "call call_1 not found"}}
    server.statuses = [httpx.Response(404, json=body)]
    with pytest.raises(VetoRequestError) as info:
        veto.run("r").wait_for_approval("call_1")
    assert info.value.status == 404


def test_guard_runs_the_tool_once_after_approval(server: FakeServer, veto: Veto) -> None:
    _held(server)
    server.statuses = [status_response("pending_approval"), status_response("approved")]
    calls: list[float] = []

    @veto.run("r").guard(wait_for_approval=30)
    def issue_refund(amount: float) -> dict[str, Any]:
        calls.append(amount)
        return {"refund_id": "R1"}

    assert issue_refund(250.0) == {"refund_id": "R1"}
    assert calls == [250.0]
    (report,) = server.report_requests
    assert report.url.path == "/v1/calls/call_1/result"
    assert len(server.check_bodies) == 1


def test_guard_denied_raises_blocked_with_the_reason(server: FakeServer, veto: Veto) -> None:
    _held(server)
    server.statuses = [status_response("denied", "not damaged")]
    ran: list[int] = []

    @veto.run("r").guard(wait_for_approval=30)
    def issue_refund(amount: float) -> None:
        ran.append(1)

    with pytest.raises(VetoBlocked) as info:
        issue_refund(250.0)
    assert ran == [] and server.report_requests == []
    assert info.value.call_id == "call_1"
    assert [v.policy_id for v in info.value.violations] == ["human_review"]
    assert "not damaged" in info.value.for_model()
    assert "issue_refund" in info.value.for_model()


def test_guard_denied_without_a_reason(server: FakeServer, veto: Veto) -> None:
    _held(server)
    server.statuses = [status_response("denied", "")]

    @veto.run("r").guard(wait_for_approval=30)
    def issue_refund(amount: float) -> None: ...

    with pytest.raises(VetoBlocked) as info:
        issue_refund(250.0)
    assert info.value.violations[0].message == "A reviewer denied this call."


def test_guard_timeout_raises_approval_required_that_says_it_is_waiting(
    server: FakeServer, veto: Veto
) -> None:
    _held(server)
    server.statuses = [status_response("pending_approval")]

    @veto.run("r").guard(wait_for_approval=3)
    def issue_refund(amount: float) -> None:
        raise AssertionError("must not run")

    with pytest.raises(ApprovalRequired) as info:
        issue_refund(250.0)
    text = info.value.for_model()
    assert "still waiting for a person" in text and "3 seconds" in text
    assert "issue_refund" in text and "has not run" in text
    assert "Refund above 100.0 requires approval." in text
    assert [v.policy_id for v in info.value.violations] == ["refund-large-needs-approval"]


def test_guard_calls_on_pending_once_before_waiting(server: FakeServer, veto: Veto) -> None:
    _held(server)
    server.statuses = [status_response("approved")]
    seen: list[tuple[str, str]] = []

    @veto.run("r").guard(
        wait_for_approval=30, on_pending=lambda cid, tool: seen.append((cid, tool))
    )
    def issue_refund(amount: float) -> None: ...

    issue_refund(250.0)
    assert seen == [("call_1", "issue_refund")]


def test_a_failing_on_pending_does_not_stop_the_wait(server: FakeServer, veto: Veto) -> None:
    _held(server)
    server.statuses = [status_response("approved")]

    def boom(call_id: str, tool: str) -> None:
        raise RuntimeError("display broke")

    @veto.run("r").guard(wait_for_approval=30, on_pending=boom)
    def issue_refund(amount: float) -> str:
        return "done"

    assert issue_refund(250.0) == "done"


@pytest.mark.parametrize("fail_mode", ["closed", "open"])
def test_guard_does_not_run_the_tool_when_polling_fails(
    server: FakeServer, make_veto: MakeVeto, fail_mode: str
) -> None:
    _held(server)
    server.statuses = [httpx.Response(503)]
    v = make_veto(fail_mode=fail_mode)
    v._sleep = lambda _s: None
    ran: list[int] = []

    @v.run("r").guard(wait_for_approval=30)
    def issue_refund(amount: float) -> None:
        ran.append(1)

    with pytest.raises(VetoUnavailable):
        issue_refund(250.0)
    assert ran == []


def test_polling_a_dead_server_raises_unavailable(make_veto: MakeVeto, server: FakeServer) -> None:
    server.statuses = [raise_(httpx.ReadTimeout("slow"))]
    v = make_veto()
    with pytest.raises(VetoUnavailable):
        v.run("r").wait_for_approval("call_1")


def test_without_wait_a_held_call_raises_at_once(server: FakeServer, veto: Veto) -> None:
    _held(server)

    @veto.run("r").guard
    def issue_refund(amount: float) -> None:
        raise AssertionError("must not run")

    with pytest.raises(ApprovalRequired) as info:
        issue_refund(250.0)
    assert [r.method for r in server.requests] == ["POST"]
    assert "still waiting" not in info.value.for_model()
    assert "holding" in info.value.for_model()
