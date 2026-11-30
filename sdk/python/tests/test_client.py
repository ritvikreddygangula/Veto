import json
from collections.abc import Callable

import httpx
import pytest
from fakes import FakeServer, raise_, respond, violation

from veto_guard import Decision, Veto, VetoRequestError, VetoUnavailable, Violation

MakeVeto = Callable[..., Veto]


def test_check_posts_spec_body_and_parses_decision(server: FakeServer, make_veto: MakeVeto) -> None:
    server.checks = [
        respond("block", call_id="call_9", violations=[violation("refund-cap", "too big")])
    ]
    run = make_veto(agent_id="support-bot").run("run_1")

    d = run.check("issue_refund", {"order_id": "A-1", "amount": 12.0}, idempotency_key="k1")

    assert server.check_bodies == [
        {
            "run_id": "run_1",
            "agent_id": "support-bot",
            "tool": "issue_refund",
            "args": {"order_id": "A-1", "amount": 12.0},
            "idempotency_key": "k1",
        }
    ]
    assert isinstance(d, Decision)
    assert (d.call_id, d.decision, d.allowed, d.seq) == ("call_9", "block", False, 1)
    assert d.violations == [Violation("refund-cap", "block", "too big", False)]
    assert (d.policy_version, d.latency_us) == ("sha256:abc", 12)


def test_allow_decision_is_allowed(make_veto: MakeVeto) -> None:
    assert make_veto().run("r").check("t").allowed is True


def test_check_args_default_to_empty_object(server: FakeServer, make_veto: MakeVeto) -> None:
    make_veto().run("r").check("t")
    assert server.check_bodies[0]["args"] == {}


def test_check_generates_idempotency_key_when_none(server: FakeServer, make_veto: MakeVeto) -> None:
    run = make_veto().run("r")
    run.check("t")
    run.check("t")
    first, second = (b["idempotency_key"] for b in server.check_bodies)
    assert first and second and first != second


def test_start_run_ids_are_uuid4_hex_and_unique(make_veto: MakeVeto) -> None:
    veto = make_veto()
    a, b = veto.start_run().run_id, veto.start_run().run_id
    assert len(a) == 32 and int(a, 16) >= 0 and a != b


def test_run_uses_given_id(make_veto: MakeVeto) -> None:
    veto = make_veto()
    run = veto.run("my-run")
    assert run.run_id == "my-run" and run.veto is veto


def test_report_posts_status_and_result(server: FakeServer, make_veto: MakeVeto) -> None:
    run = make_veto().run("r")
    assert run.report("call_1", "succeeded", {"refund_id": "R-1"}) is None
    run.report("call_2", "failed")
    first, second = server.report_requests
    assert first.url.path == "/v1/calls/call_1/result"
    assert json.loads(first.content) == {"status": "succeeded", "result": {"refund_id": "R-1"}}
    assert json.loads(second.content) == {"status": "failed", "result": {}}


def _error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": f"{code} here"}})


@pytest.mark.parametrize(("status", "code"), [(400, "invalid_request"), (409, "conflict")])
def test_check_4xx_raises_request_error_with_code(
    server: FakeServer, make_veto: MakeVeto, status: int, code: str
) -> None:
    server.checks = [_error(status, code)]
    with pytest.raises(VetoRequestError) as info:
        make_veto().run("r").check("t")
    assert (info.value.status, info.value.code) == (status, code)
    assert f"{code} here" in str(info.value)


@pytest.mark.parametrize(("status", "code"), [(404, "not_found"), (409, "conflict")])
def test_report_4xx_raises_request_error(
    server: FakeServer, make_veto: MakeVeto, status: int, code: str
) -> None:
    server.report = _error(status, code)
    with pytest.raises(VetoRequestError) as info:
        make_veto().run("r").report("call_x", "succeeded")
    assert (info.value.status, info.value.code) == (status, code)


def test_4xx_without_error_body_still_raises_request_error(
    server: FakeServer, make_veto: MakeVeto
) -> None:
    server.checks = [httpx.Response(400, content=b"<html>")]
    with pytest.raises(VetoRequestError) as info:
        make_veto().run("r").check("t")
    assert (info.value.status, info.value.code) == (400, "http_400")


@pytest.mark.parametrize("status", [500, 503])
def test_server_5xx_raises_unavailable(
    server: FakeServer, make_veto: MakeVeto, status: int
) -> None:
    server.checks = [_error(status, "internal")]
    with pytest.raises(VetoUnavailable):
        make_veto().run("r").check("t")


def test_connect_error_raises_unavailable(server: FakeServer, make_veto: MakeVeto) -> None:
    server.checks = [raise_(httpx.ConnectError("refused"))]
    with pytest.raises(VetoUnavailable, match="refused"):
        make_veto().run("r").check("t")


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json=[1]),
        httpx.Response(200, json={"call_id": "c"}),
        respond("maybe"),
        httpx.Response(200, json={**respond().json(), "violations": [{"policy_id": 1}]}),
        httpx.Response(200, json={**respond().json(), "seq": "1"}),
    ],
)
def test_malformed_200_raises_unavailable(
    server: FakeServer, make_veto: MakeVeto, response: httpx.Response
) -> None:
    server.checks = [response]
    with pytest.raises(VetoUnavailable, match="unexpected response"):
        make_veto().run("r").check("t")


def test_fail_mode_must_be_closed_or_open() -> None:
    with pytest.raises(ValueError, match="fail_mode"):
        Veto("http://x", fail_mode="maybe")


def test_veto_is_a_context_manager_and_closes_client(server: FakeServer) -> None:
    with Veto("http://veto.test", transport=httpx.MockTransport(server)) as veto:
        veto.run("r").check("t")
    with pytest.raises(RuntimeError):
        veto.run("r").check("t")
