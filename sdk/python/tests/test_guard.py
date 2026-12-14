import inspect
import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fakes import FakeServer, raise_, respond, violation

from veto_guard import (
    ApprovalRequired,
    Veto,
    VetoBlocked,
    VetoRequestError,
    VetoUnavailable,
)

MakeVeto = Callable[..., Veto]


def _report_body(server: FakeServer) -> dict[str, Any]:
    (req,) = server.report_requests
    body: dict[str, Any] = json.loads(req.content)
    return body


def _warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "veto_guard" and r.levelno == logging.WARNING]


def test_allow_runs_function_and_reports_success(server: FakeServer, make_veto: MakeVeto) -> None:
    run = make_veto().run("r")

    @run.guard
    def issue_refund(order_id: str, amount: float) -> dict[str, Any]:
        return {"refund_id": f"R-{order_id}", "amount": amount}

    assert issue_refund("A-1", amount=12.0) == {"refund_id": "R-A-1", "amount": 12.0}
    (check,) = server.check_bodies
    assert (check["tool"], check["args"]) == ("issue_refund", {"order_id": "A-1", "amount": 12.0})
    assert server.report_requests[0].url.path == "/v1/calls/call_1/result"
    assert _report_body(server) == {
        "status": "succeeded",
        "result": {"refund_id": "R-A-1", "amount": 12.0},
    }


def test_tool_name_override(server: FakeServer, make_veto: MakeVeto) -> None:
    run = make_veto().run("r")

    @run.guard(tool="lookup_order")
    def get_order(order_id: str) -> str:
        return "found"

    assert get_order("A-1") == "found"
    assert server.check_bodies[0]["tool"] == "lookup_order"
    assert _report_body(server)["result"] == {"value": "found"}


def test_bare_parenthesized_guard_uses_function_name(
    server: FakeServer, make_veto: MakeVeto
) -> None:
    run = make_veto().run("r")

    @run.guard()
    def send_email(to: str) -> None:
        return None

    send_email("a@example.com")
    assert server.check_bodies[0]["tool"] == "send_email"
    assert _report_body(server)["result"] == {}


@pytest.mark.parametrize(
    ("decision", "exc_type", "prefix"),
    [("block", VetoBlocked, "blocked by Veto"), ("require_approval", ApprovalRequired, "approval")],
)
def test_denied_calls_raise_and_never_run(
    server: FakeServer, make_veto: MakeVeto, decision: str, exc_type: type, prefix: str
) -> None:
    server.checks = [
        respond(
            decision,
            call_id="call_7",
            violations=[violation("refund-amount-cap", "over 500"), violation("p2", "second")],
        )
    ]
    ran: list[bool] = []
    run = make_veto().run("r")

    @run.guard
    def issue_refund(amount: float) -> None:
        ran.append(True)

    with pytest.raises(exc_type) as info:
        issue_refund(900.0)
    assert ran == []
    assert server.report_requests == []
    assert info.value.call_id == "call_7"
    assert [v.policy_id for v in info.value.violations] == ["refund-amount-cap", "p2"]
    text = str(info.value)
    assert text.startswith(prefix)
    assert "over 500" in text and "second" in text and "call_7" in text


def test_function_exception_is_reported_and_reraised_unchanged(
    server: FakeServer, make_veto: MakeVeto
) -> None:
    run = make_veto().run("r")
    boom = ValueError("order not found")

    @run.guard
    def lookup_order(order_id: str) -> None:
        raise boom

    with pytest.raises(ValueError) as info:
        lookup_order("A-1")
    assert info.value is boom
    assert _report_body(server) == {"status": "failed", "result": {"error": "ValueError"}}


REPORT_FAILURES = [
    httpx.Response(500),
    httpx.Response(409, json={"error": {"code": "conflict", "message": "already reported"}}),
    raise_(httpx.ConnectError("refused")),
    raise_(httpx.ReadTimeout("slow")),
]


@pytest.mark.parametrize("failure", REPORT_FAILURES)
def test_report_failure_never_masks_the_return_value(
    server: FakeServer, make_veto: MakeVeto, caplog: pytest.LogCaptureFixture, failure: Any
) -> None:
    server.report = failure
    run = make_veto().run("r")
    sentinel = object()

    @run.guard
    def tool() -> object:
        return sentinel

    with caplog.at_level(logging.WARNING, logger="veto_guard"):
        assert tool() is sentinel
    (record,) = _warnings(caplog)
    assert "call_1" in record.getMessage()


@pytest.mark.parametrize("failure", REPORT_FAILURES)
def test_report_failure_never_masks_the_exception(
    server: FakeServer, make_veto: MakeVeto, caplog: pytest.LogCaptureFixture, failure: Any
) -> None:
    server.report = failure
    run = make_veto().run("r")
    boom = KeyError("x")

    @run.guard
    def tool() -> None:
        raise boom

    with caplog.at_level(logging.WARNING, logger="veto_guard"), pytest.raises(KeyError) as info:
        tool()
    assert info.value is boom
    assert len(_warnings(caplog)) == 1


def test_fail_closed_raises_unavailable_and_never_runs(
    server: FakeServer, make_veto: MakeVeto
) -> None:
    server.checks = [raise_(httpx.ConnectError("refused"))]
    ran: list[bool] = []
    run = make_veto().run("r")

    @run.guard
    def tool() -> None:
        ran.append(True)

    with pytest.raises(VetoUnavailable):
        tool()
    assert ran == []


@pytest.mark.parametrize(
    "outage",
    [raise_(httpx.ConnectError("refused")), raise_(httpx.ReadTimeout("slow")), httpx.Response(503)],
)
def test_fail_open_runs_without_reporting_and_warns(
    server: FakeServer, make_veto: MakeVeto, caplog: pytest.LogCaptureFixture, outage: Any
) -> None:
    server.checks = [outage]
    run = make_veto(fail_mode="open").run("r")

    @run.guard
    def tool(x: int) -> int:
        return x * 2

    with caplog.at_level(logging.WARNING, logger="veto_guard"):
        assert tool(21) == 42
    assert server.report_requests == []
    (record,) = _warnings(caplog)
    assert "fail_mode=open" in record.getMessage() and "tool" in record.getMessage()


@pytest.mark.parametrize("fail_mode", ["closed", "open"])
def test_request_error_raises_in_both_fail_modes(
    server: FakeServer, make_veto: MakeVeto, fail_mode: str
) -> None:
    server.checks = [
        httpx.Response(400, json={"error": {"code": "invalid_request", "message": "bad args"}})
    ]
    ran: list[bool] = []
    run = make_veto(fail_mode=fail_mode).run("r")

    @run.guard
    def tool() -> None:
        ran.append(True)

    with pytest.raises(VetoRequestError):
        tool()
    assert ran == []


def test_unencodable_args_raise_before_any_request(server: FakeServer, make_veto: MakeVeto) -> None:
    run = make_veto(fail_mode="open").run("r")

    @run.guard
    def tool(x: float) -> None: ...

    with pytest.raises(VetoRequestError, match="invalid_args"):
        tool(float("nan"))
    assert server.requests == []


def test_wrong_arguments_raise_type_error_without_a_check(
    server: FakeServer, make_veto: MakeVeto
) -> None:
    run = make_veto().run("r")

    @run.guard
    def tool(x: int) -> None: ...

    with pytest.raises(TypeError):
        tool(1, 2)  # type: ignore[call-arg]
    assert server.requests == []


def test_wraps_keeps_name_doc_and_signature(make_veto: MakeVeto) -> None:
    run = make_veto().run("r")

    def issue_refund(order_id: str, amount: float = 1.0) -> dict[str, Any]:
        """Refund an order."""
        return {}

    guarded = run.guard(issue_refund)
    assert guarded.__name__ == "issue_refund"
    assert guarded.__doc__ == "Refund an order."
    assert inspect.signature(guarded) == inspect.signature(issue_refund)


def test_each_guarded_call_sends_a_fresh_idempotency_key(
    server: FakeServer, make_veto: MakeVeto
) -> None:
    run = make_veto().run("r")

    @run.guard
    def tool() -> None: ...

    tool()
    tool()
    keys = [b["idempotency_key"] for b in server.check_bodies]
    assert len(keys) == 2 and all(keys) and keys[0] != keys[1]


def test_async_generators_are_refused_at_decoration(make_veto: MakeVeto) -> None:
    run = make_veto().run("r")

    async def tool():  # type: ignore[no-untyped-def]
        yield 1

    with pytest.raises(TypeError, match="async generator"):
        run.guard(tool)


@pytest.mark.parametrize("name", ["", "has space", "x" * 129])
def test_invalid_tool_names_are_refused_at_decoration(make_veto: MakeVeto, name: str) -> None:
    run = make_veto().run("r")
    with pytest.raises(ValueError, match="tool name"):
        run.guard(tool=name)(lambda: None)


def test_lambda_without_tool_name_is_refused(make_veto: MakeVeto) -> None:
    with pytest.raises(ValueError, match="tool name"):
        make_veto().run("r").guard(lambda: None)


def test_generator_functions_are_refused_at_decoration(make_veto: MakeVeto) -> None:
    def tool() -> Any:
        yield 1

    with pytest.raises(TypeError, match="generator"):
        make_veto().run("r").guard(tool)


@pytest.mark.parametrize("bad", ["\ud800", "a\x00b", float("nan"), 2**70])
def test_manual_check_refuses_unsafe_args_with_a_veto_error(
    server: FakeServer, make_veto: MakeVeto, bad: Any
) -> None:
    with pytest.raises(VetoRequestError, match="invalid_args"):
        make_veto().run("r").check("t", {"x": bad})
    assert server.requests == []


def test_guarded_surrogate_arg_raises_veto_error_not_unicode_error(
    server: FakeServer, make_veto: MakeVeto
) -> None:
    run = make_veto().run("r")

    @run.guard
    def tool(x: str) -> None: ...

    with pytest.raises(VetoRequestError):
        tool("\ud800")
    assert server.requests == []


def test_result_the_server_would_refuse_still_reports_succeeded(
    server: FakeServer, make_veto: MakeVeto
) -> None:
    run = make_veto().run("r")

    @run.guard
    def tool() -> str:
        return "x" * 2_000_000

    assert len(tool()) == 2_000_000
    body = _report_body(server)
    assert body["status"] == "succeeded"
    assert len(body["result"]["value"]) <= 4100


@pytest.mark.parametrize(
    ("decision", "exc_type", "opening"),
    [
        ("block", VetoBlocked, "Veto blocked the issue_refund call, so it did not run."),
        (
            "require_approval",
            ApprovalRequired,
            "Veto is holding the issue_refund call for human approval, so it has not run.",
        ),
    ],
)
def test_denied_calls_explain_themselves_to_the_model(
    server: FakeServer, make_veto: MakeVeto, decision: str, exc_type: type, opening: str
) -> None:
    server.checks = [
        respond(
            decision,
            call_id="call_7",
            violations=[violation("refund-amount-cap", "Refunds over 500 need a person.")],
        )
    ]
    run = make_veto().run("r")

    @run.guard
    def issue_refund(amount: float) -> None:
        return None

    with pytest.raises(exc_type) as info:
        issue_refund(900.0)
    assert info.value.tool == "issue_refund"
    text = info.value.for_model()
    assert text.startswith(opening)
    assert "Reason: Refunds over 500 need a person." in text
    assert "Do not say it happened" in text
    # Ids are for logs, not for the end user's reply.
    assert "call_7" not in text and "refund-amount-cap" not in text


def test_for_model_without_tool_or_reasons() -> None:
    exc = VetoBlocked([], "call_1")
    assert exc.tool is None
    assert exc.for_model().startswith("Veto blocked this call, so it did not run.")
    assert "Reason: no reason given." in exc.for_model()
