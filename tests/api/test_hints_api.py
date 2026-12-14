"""GET /v1/admin/hints: what repeated admin decisions suggest, never applied (D-058)."""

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


async def _decide(
    c: httpx.AsyncClient,
    run: str,
    amount: float,
    outcome: str = "approve",
    category: str = "damaged",
) -> None:
    look = {"run_id": run, "agent_id": "bot", "tool": "lookup_order", "args": {"order_id": "A-1"}}
    call = (await c.post("/v1/check", json=look)).json()
    await c.post(f"/v1/calls/{call['call_id']}/result", json={"status": "succeeded", "result": {}})
    body = {
        "run_id": run,
        "agent_id": "bot",
        "tool": "issue_refund",
        "args": {"order_id": "A-1", "amount": amount, "category": category},
    }
    held = (await c.post("/v1/check", json=body)).json()
    assert held["decision"] == "require_approval"
    resp = await c.post(
        f"/v1/calls/{held['call_id']}/{outcome}",
        headers=ADMIN,
        json={
            "reviewer": "dana",
            "reason": "ok",
            "scope": "category",
            "conditions": {"arg_max": {"amount": 300}, "arg_equals": {"category": category}},
        },
    )
    assert resp.status_code == 200, resp.text


async def _hints(c: httpx.AsyncClient, query: str = "") -> dict[str, Any]:
    resp = await c.get(f"/v1/admin/hints{query}", headers=ADMIN)
    assert resp.status_code == 200, resp.text
    return dict(resp.json())


async def test_three_matching_approvals_make_one_hint(c: httpx.AsyncClient) -> None:
    for i in range(3):
        await _decide(c, f"r{i}", 150.0 + i)
    body = await _hints(c)
    (hint,) = body["hints"]
    assert hint["tool"] == "issue_refund"
    assert hint["outcome"] == "allow" and hint["count"] == 3
    assert len(hint["feedback_ids"]) == 3
    assert hint["before"] != hint["after"]
    assert "veto suggestions generate" in hint["next_step"] and "issue_refund" in hint["next_step"]


async def test_two_is_not_enough_and_says_so_in_skipped(c: httpx.AsyncClient) -> None:
    for i in range(2):
        await _decide(c, f"r{i}", 150.0)
    body = await _hints(c)
    assert body["hints"] == []
    assert any("3" in s["reason"] for s in body["skipped"])
    assert (await _hints(c, "?min_agree=2"))["hints"]


async def test_conflicting_decisions_make_no_hint(c: httpx.AsyncClient) -> None:
    await _decide(c, "r0", 150.0)
    await _decide(c, "r1", 150.0)
    await _decide(c, "r2", 150.0, outcome="deny")
    assert (await _hints(c))["hints"] == []


async def test_hint_never_changes_the_rules(c: httpx.AsyncClient) -> None:
    for i in range(3):
        await _decide(c, f"r{i}", 150.0)
    before = (await c.get("/v1/policies/versions", headers=ADMIN)).json()
    await _hints(c)
    assert (await c.get("/v1/policies/versions", headers=ADMIN)).json() == before


async def test_hints_need_the_admin_token(c: httpx.AsyncClient) -> None:
    assert (await c.get("/v1/admin/hints")).status_code == 401


@pytest.mark.parametrize("query", ["min_agree=0", "min_agree=x", "min_agree=1000"])
async def test_min_agree_is_validated(c: httpx.AsyncClient, query: str) -> None:
    resp = await c.get(f"/v1/admin/hints?{query}", headers=ADMIN)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_request"
