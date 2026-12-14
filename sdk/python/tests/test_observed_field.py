"""Observe mode: the server answers allow and says what the rules would have decided."""

import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fakes import FakeServer, decision_body, violation

from veto_guard import Veto

MakeVeto = Callable[..., Veto]


def _observed(observed: str | None) -> httpx.Response:
    body: dict[str, Any] = decision_body(
        "allow", violations=[violation("refund-cap", "Refund is over the cap.")]
    )
    body["observed"] = observed
    return httpx.Response(200, json=body)


def test_decision_carries_the_observed_value(server: FakeServer, make_veto: MakeVeto) -> None:
    server.checks = [_observed("block")]
    d = make_veto().run("r").check("issue_refund", {"amount": 900})
    assert d.allowed is True
    assert d.observed == "block"


def test_an_older_server_without_the_field_means_none(
    server: FakeServer, make_veto: MakeVeto
) -> None:
    server.checks = [httpx.Response(200, json=decision_body("allow"))]
    assert make_veto().run("r").check("t").observed is None


def test_the_guard_runs_the_tool_and_warns_what_enforce_would_do(
    server: FakeServer, make_veto: MakeVeto, caplog: pytest.LogCaptureFixture
) -> None:
    server.checks = [_observed("block")]
    run = make_veto().run("r")

    @run.guard
    def issue_refund(amount: float) -> dict[str, Any]:
        return {"ok": True}

    with caplog.at_level(logging.WARNING, logger="veto_guard"):
        assert issue_refund(900.0) == {"ok": True}
    messages = [r.getMessage() for r in caplog.records if r.name == "veto_guard"]
    assert any("would have been blocked" in m and "Refund is over the cap." in m for m in messages)
