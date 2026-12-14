"""Held calls and receipts say who asked and what that user did before (D-057)."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.state.memory import MemoryStore

ADMIN = {"Authorization": "Bearer admin"}
CTX = {"X-Veto-Context-Token": "ctx"}


@pytest.fixture
async def c(engine: Engine) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(
        engine,
        MemoryStore(),
        admin_token="admin",
        context_token="ctx",
        feedback_redact=["context.card"],
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield client


async def _refund(
    c: httpx.AsyncClient, run: str, amount: float, user: Any = "u1", **extra: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "run_id": run,
        "agent_id": "support-bot",
        "tool": "issue_refund",
        "args": {"order_id": "A-1", "amount": amount},
    }
    if user is not None:
        body["context"] = {"user_id": user, **extra}
    headers = CTX if user is not None else {}
    return dict((await c.post("/v1/check", json=body, headers=headers)).json())


async def _lookup(c: httpx.AsyncClient, run: str) -> None:
    body = {
        "run_id": run,
        "agent_id": "support-bot",
        "tool": "lookup_order",
        "args": {"order_id": "A-1"},
    }
    call = (await c.post("/v1/check", json=body)).json()
    await c.post(f"/v1/calls/{call['call_id']}/result", json={"status": "succeeded", "result": {}})


async def test_held_refund_shows_third_refund_this_week(c: httpx.AsyncClient) -> None:
    for run in ("r1", "r2", "r3"):
        await _lookup(c, run)
        await _refund(c, run, 150.0)
    held = (await c.get("/v1/approvals", headers=ADMIN)).json()["approvals"]
    assert len(held) == 3
    newest = held[-1]
    hist = newest["user_history"]
    assert hist["counts"]["total"] == 2  # before this one
    assert hist["counts"]["held"] == 2
    assert hist["nth"] == 3
    assert hist["amount_total"] == 300.0
    assert hist["tool"] == "issue_refund" and hist["days"] == 7
    assert len(hist["recent"]) == 2
    assert newest["call_id"] not in [r["call_id"] for r in hist["recent"]]
    assert newest["agent_id"] == "support-bot"


async def test_no_user_id_means_null_history(c: httpx.AsyncClient) -> None:
    await _lookup(c, "r1")
    await _refund(c, "r1", 150.0, user=None)
    (item,) = (await c.get("/v1/approvals", headers=ADMIN)).json()["approvals"]
    assert item["user_history"] is None


async def test_a_non_string_user_id_means_null_history(c: httpx.AsyncClient) -> None:
    await _lookup(c, "r1")
    await _refund(c, "r1", 150.0, user=7)
    (item,) = (await c.get("/v1/approvals", headers=ADMIN)).json()["approvals"]
    assert item["user_history"] is None


async def test_history_never_includes_another_user(c: httpx.AsyncClient) -> None:
    await _lookup(c, "r1")
    await _refund(c, "r1", 150.0, user="u10")
    await _lookup(c, "r2")
    await _refund(c, "r2", 150.0, user="u1")
    items = (await c.get("/v1/approvals", headers=ADMIN)).json()["approvals"]
    mine = next(i for i in items if i["context"]["user_id"] == "u1")
    assert mine["user_history"]["counts"]["total"] == 0 and mine["user_history"]["nth"] == 1


async def test_history_applies_the_redaction_paths(c: httpx.AsyncClient) -> None:
    await _lookup(c, "r1")
    await _refund(c, "r1", 150.0, card="4242")
    await _lookup(c, "r2")
    await _refund(c, "r2", 150.0, card="4242")
    items = (await c.get("/v1/approvals", headers=ADMIN)).json()["approvals"]
    recent = items[-1]["user_history"]["recent"]
    assert recent and "card" not in str(recent)


@pytest.mark.parametrize("query", ["days=0", "days=91", "days=x"])
async def test_bad_days_is_400(c: httpx.AsyncClient, query: str) -> None:
    resp = await c.get(f"/v1/approvals?{query}", headers=ADMIN)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_request"


async def test_the_receipt_carries_the_same_history(c: httpx.AsyncClient) -> None:
    await _lookup(c, "r1")
    await _refund(c, "r1", 150.0)
    await _lookup(c, "r2")
    second = await _refund(c, "r2", 150.0)
    r = (await c.get(f"/v1/admin/calls/{second['call_id']}", headers=ADMIN)).json()
    assert r["user_history"]["nth"] == 2
