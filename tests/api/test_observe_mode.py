"""Observe mode: the rules decide and the call is recorded, but nothing is blocked or held."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import parse_policies
from veto.state.base import CallRecord
from veto.state.memory import MemoryStore

ADMIN = {"Authorization": "Bearer admin"}


def _client(engine: Engine, mode: str, notified: list[CallRecord] | None = None) -> Any:
    async def notifier(record: CallRecord) -> None:
        assert notified is not None
        notified.append(record)

    app = create_app(
        engine,
        MemoryStore(),
        admin_token="admin",
        notifier=notifier if notified is not None else None,
        mode=mode,  # type: ignore[arg-type]
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://t")


@pytest.fixture
async def observe(engine: Engine) -> AsyncIterator[httpx.AsyncClient]:
    async with _client(engine, "observe") as c:
        yield c


async def _lookup(c: httpx.AsyncClient, run: str) -> None:
    body = {"run_id": run, "tool": "lookup_order", "args": {"order_id": "A-1"}}
    call = (await c.post("/v1/check", json=body)).json()
    done = {"status": "succeeded", "result": {}}
    await c.post(f"/v1/calls/{call['call_id']}/result", json=done)


def _refund(run: str, amount: float, order: str = "A-1") -> dict[str, Any]:
    return {"run_id": run, "tool": "issue_refund", "args": {"order_id": order, "amount": amount}}


async def test_observe_returns_allow_and_names_what_enforce_would_do(
    observe: httpx.AsyncClient,
) -> None:
    body = (await observe.post("/v1/check", json=_refund("r", 900.0))).json()
    assert body["decision"] == "allow"
    assert body["observed"] == "block"
    assert body["violations"]  # the caller can still log why


async def test_observe_holds_nothing(observe: httpx.AsyncClient) -> None:
    await _lookup(observe, "r")
    body = (await observe.post("/v1/check", json=_refund("r", 250.0))).json()
    assert body["decision"] == "allow"
    assert body["observed"] == "require_approval"
    held = (await observe.get("/v1/approvals", headers=ADMIN)).json()["approvals"]
    assert held == []
    call = (await observe.get(f"/v1/calls/{body['call_id']}")).json()
    assert call["status"] == "allowed"


async def test_observe_sends_no_approval_webhook(engine: Engine) -> None:
    notified: list[CallRecord] = []
    async with _client(engine, "observe", notified) as c:
        await _lookup(c, "r")
        await c.post("/v1/check", json=_refund("r", 250.0))
    assert notified == []


async def test_enforce_is_untouched(engine: Engine) -> None:
    async with _client(engine, "enforce") as c:
        body = (await c.post("/v1/check", json=_refund("r", 900.0))).json()
    assert body["decision"] == "block"
    assert body["observed"] is None


async def test_an_allowed_call_has_no_observed_decision(observe: httpx.AsyncClient) -> None:
    body = (
        await observe.post(
            "/v1/check",
            json={"run_id": "r", "tool": "lookup_order", "args": {"order_id": "A-1"}},
        )
    ).json()
    assert body["decision"] == "allow"
    assert body["observed"] is None


HISTORY_RULES = """
version: 1
policies:
  - id: never-drop
    tools: [drop_table]
    effect: block
    violation: "true"
    message: never drop a table
  - id: audit-after-drop
    tools: [audit]
    effect: block
    violation: 'history.exists(h, h.tool == "drop_table" && h.status == "succeeded")'
    message: a table was dropped earlier in this run
"""


async def test_observed_call_counts_in_history() -> None:
    # In observe mode the dropped table really was dropped, so later rules must see it.
    engine = Engine.from_policy_set(parse_policies(HISTORY_RULES, "test"))
    async with _client(engine, "observe") as c:
        first = (
            await c.post("/v1/check", json={"run_id": "r", "tool": "drop_table", "args": {}})
        ).json()
        assert first["decision"] == "allow"
        assert first["observed"] == "block"
        done = {"status": "succeeded", "result": {}}
        await c.post(f"/v1/calls/{first['call_id']}/result", json=done)
        second = (
            await c.post("/v1/check", json={"run_id": "r", "tool": "audit", "args": {}})
        ).json()
    assert second["observed"] == "block"
    assert second["violations"][0]["policy_id"] == "audit-after-drop"


async def test_replayed_check_returns_the_same_observed_answer(
    observe: httpx.AsyncClient,
) -> None:
    body = {**_refund("r", 900.0), "idempotency_key": "k1"}
    first = (await observe.post("/v1/check", json=body)).json()
    again = (await observe.post("/v1/check", json=body)).json()
    assert again["call_id"] == first["call_id"]
    assert again["decision"] == "allow"
    assert again["observed"] == "block"
