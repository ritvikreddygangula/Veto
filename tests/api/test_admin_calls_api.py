"""GET /v1/admin/calls and /v1/admin/calls/{id}: the dashboard's calls list and receipts."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.state.memory import MemoryStore

ADMIN = {"Authorization": "Bearer admin"}


@pytest.fixture
async def c(engine: Engine) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(engine, MemoryStore(), admin_token="admin")
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield client


async def _lookup(c: httpx.AsyncClient, run: str, order: str = "A-1") -> dict[str, Any]:
    body = {
        "run_id": run,
        "agent_id": "support-bot",
        "tool": "lookup_order",
        "args": {"order_id": order},
    }
    call = (await c.post("/v1/check", json=body)).json()
    await c.post(f"/v1/calls/{call['call_id']}/result", json={"status": "succeeded", "result": {}})
    return dict(call)


async def _refund(c: httpx.AsyncClient, run: str, amount: float) -> dict[str, Any]:
    body = {
        "run_id": run,
        "agent_id": "support-bot",
        "tool": "issue_refund",
        "args": {"order_id": "A-1", "amount": amount},
    }
    return dict((await c.post("/v1/check", json=body)).json())


async def test_list_needs_the_admin_token(c: httpx.AsyncClient) -> None:
    assert (await c.get("/v1/admin/calls")).status_code == 401
    assert (await c.get("/v1/admin/calls/x")).status_code == 401


async def test_list_filters_and_returns_next_cursor(c: httpx.AsyncClient) -> None:
    await _lookup(c, "r1")
    held = await _refund(c, "r1", 250.0)
    blocked = await _refund(c, "r2", 900.0)
    body = (await c.get("/v1/admin/calls", headers=ADMIN)).json()
    ids = [x["call_id"] for x in body["calls"]]
    assert ids[:2] == [blocked["call_id"], held["call_id"]] and len(ids) == 3
    assert body["next"] is None
    first = body["calls"][0]
    assert first["tool"] == "issue_refund" and first["decision"] == "block"
    assert first["observed"] is None and first["args"]["amount"] == 900.0
    assert first["violations"] and set(first["violations"][0]) <= {
        "policy_id",
        "message",
        "fix",
    }
    only = (await c.get("/v1/admin/calls?decision=require_approval", headers=ADMIN)).json()
    assert [x["call_id"] for x in only["calls"]] == [held["call_id"]]
    page = (await c.get("/v1/admin/calls?limit=2", headers=ADMIN)).json()
    assert len(page["calls"]) == 2 and page["next"] == page["calls"][-1]["call_id"]
    rest = (await c.get(f"/v1/admin/calls?limit=2&before={page['next']}", headers=ADMIN)).json()
    assert len(rest["calls"]) == 1 and rest["next"] is None


@pytest.mark.parametrize("query", ["limit=0", "limit=501", "limit=abc"])
async def test_bad_limit_is_400_invalid_request(c: httpx.AsyncClient, query: str) -> None:
    resp = await c.get(f"/v1/admin/calls?{query}", headers=ADMIN)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_request"


async def test_receipt_has_run_before_and_review_fields(c: httpx.AsyncClient) -> None:
    await _lookup(c, "r1")
    held = await _refund(c, "r1", 250.0)
    done = await c.post(
        f"/v1/calls/{held['call_id']}/approve",
        headers=ADMIN,
        json={"reviewer": "dana", "reason": "damaged", "scope": "this_call"},
    )
    assert done.status_code == 200
    r = (await c.get(f"/v1/admin/calls/{held['call_id']}", headers=ADMIN)).json()
    assert r["tool"] == "issue_refund" and r["status"] == "approved"
    assert (r["reviewer"], r["review_reason"]) == ("dana", "damaged")
    assert r["reviewed_at"] and r["agent_id"] == "support-bot" and r["policy_version"]
    assert [(x["seq"], x["tool"]) for x in r["run_before"]] == [(1, "lookup_order")]
    assert {"context", "result", "shadow", "latency_us", "observed"} <= set(r)


async def test_receipt_of_unknown_call_is_404(c: httpx.AsyncClient) -> None:
    resp = await c.get("/v1/admin/calls/call_nope", headers=ADMIN)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


async def test_receipt_shows_observed_decision(engine: Engine) -> None:
    app = create_app(engine, MemoryStore(), admin_token="admin", mode="observe")
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        call = await _refund(c, "r1", 900.0)
        r = (await c.get(f"/v1/admin/calls/{call['call_id']}", headers=ADMIN)).json()
    assert r["decision"] == "allow" and r["observed"] == "block"
