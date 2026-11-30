from collections.abc import Callable

import httpx
import pytest
from fakes import FakeServer, raise_, respond

from veto_guard import Veto, VetoUnavailable

MakeVeto = Callable[..., Veto]


def _recording(veto: Veto) -> list[float]:
    waits: list[float] = []
    veto._sleep = waits.append
    return waits


def test_connect_error_retried_twice_then_unavailable(
    server: FakeServer, make_veto: MakeVeto
) -> None:
    server.checks = [raise_(httpx.ConnectError("refused"))]
    veto = make_veto()
    waits = _recording(veto)
    with pytest.raises(VetoUnavailable):
        veto.run("r").check("t")
    assert len(server.requests) == 3
    assert waits == [0.05, 0.1]


def test_connect_timeout_is_retried(server: FakeServer, make_veto: MakeVeto) -> None:
    server.checks = [raise_(httpx.ConnectTimeout("slow connect")), respond("allow")]
    assert make_veto().run("r").check("t").allowed
    assert len(server.requests) == 2


def test_retry_succeeds_on_third_attempt_with_same_idempotency_key(
    server: FakeServer, make_veto: MakeVeto
) -> None:
    refused = raise_(httpx.ConnectError("refused"))
    server.checks = [refused, refused, respond("allow")]
    assert make_veto().run("r").check("t", {"a": 1}).allowed
    keys = [b["idempotency_key"] for b in server.check_bodies]
    assert len(keys) == 3 and keys[0] and len(set(keys)) == 1


def test_caller_key_is_reused_across_retries(server: FakeServer, make_veto: MakeVeto) -> None:
    server.checks = [raise_(httpx.ConnectError("refused")), respond("allow")]
    make_veto().run("r").check("t", idempotency_key="mine")
    assert [b["idempotency_key"] for b in server.check_bodies] == ["mine", "mine"]


@pytest.mark.parametrize(
    "exc", [httpx.ReadTimeout("slow"), httpx.RemoteProtocolError("dropped"), httpx.WriteError("x")]
)
def test_errors_after_connecting_are_not_retried(
    server: FakeServer, make_veto: MakeVeto, exc: Exception
) -> None:
    server.checks = [raise_(exc), respond("allow")]
    with pytest.raises(VetoUnavailable):
        make_veto().run("r").check("t")
    assert len(server.requests) == 1


def test_500_is_not_retried(server: FakeServer, make_veto: MakeVeto) -> None:
    server.checks = [httpx.Response(500), respond("allow")]
    with pytest.raises(VetoUnavailable):
        make_veto().run("r").check("t")
    assert len(server.requests) == 1


def test_report_retries_connect_errors_only(server: FakeServer, make_veto: MakeVeto) -> None:
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("refused")
        return httpx.Response(204)

    server.report = flaky
    make_veto().run("r").report("call_1", "succeeded")
    assert calls["n"] == 2

    server.report = raise_(httpx.ReadTimeout("slow"))
    with pytest.raises(VetoUnavailable):
        make_veto().run("r").report("call_1", "succeeded")
