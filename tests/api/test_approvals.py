"""Approvals over HTTP, on the real engine and MemoryStore."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.state.memory import MemoryStore

TOKEN = "admin-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
REVIEW = {"reviewer": "dana", "reason": "damaged item", "scope": "this_call"}


@pytest.fixture
async def api(engine: Engine) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(engine, MemoryStore(), admin_token=TOKEN)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


async def _check(api: httpx.AsyncClient, run: str, tool: str, **args: Any) -> dict[str, Any]:
    resp = await api.post("/v1/check", json={"run_id": run, "tool": tool, "args": args})
    assert resp.status_code == 200
    body: dict[str, Any] = resp.json()
    return body


async def _held_refund(api: httpx.AsyncClient, run: str = "r1", amount: float = 250) -> str:
    look = await _check(api, run, "lookup_order", order_id="A-1001")
    if look["seq"] == 1:
        done = {"status": "succeeded", "result": {"order_id": "A-1001"}}
        await api.post(f"/v1/calls/{look['call_id']}/result", json=done)
    refund = await _check(api, run, "issue_refund", order_id="A-1001", amount=amount)
    assert refund["decision"] == "require_approval"
    return str(refund["call_id"])


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/approvals"),
        ("POST", "/v1/calls/call_x/approve"),
        ("POST", "/v1/calls/call_x/deny"),
    ],
)
async def test_admin_routes_need_the_token(api: httpx.AsyncClient, method: str, path: str) -> None:
    resp = await api.request(method, path, json=REVIEW if method == "POST" else None)
    assert resp.status_code == 401
    wrong = await api.request(method, path, headers={"Authorization": "Bearer nope"}, json=REVIEW)
    assert wrong.status_code == 401


async def test_admin_routes_are_503_when_no_token_is_set(engine: Engine) -> None:
    app = create_app(engine, MemoryStore())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        resp = await c.get("/v1/approvals", headers=AUTH)
        assert resp.status_code == 503
        assert (await c.post("/v1/calls/x/approve", headers=AUTH, json=REVIEW)).status_code == 503
        assert (await c.post("/v1/check", json={"run_id": "r", "tool": "t"})).status_code == 200


async def test_list_shows_pending_calls_oldest_first(api: httpx.AsyncClient) -> None:
    first = await _held_refund(api, "a")
    second = await _held_refund(api, "b", amount=300)
    resp = await api.get("/v1/approvals", headers=AUTH)
    assert resp.status_code == 200
    items = resp.json()["approvals"]
    assert [i["call_id"] for i in items] == [first, second]
    assert items[0]["tool"] == "issue_refund"
    assert items[0]["args"] == {"order_id": "A-1001", "amount": 250}
    assert items[0]["run_id"] == "a"
    assert items[0]["violations"][0]["policy_id"] == "refund-large-needs-approval"
    assert "created_at" in items[0]


async def test_list_limit_is_validated(api: httpx.AsyncClient) -> None:
    await _held_refund(api, "a")
    await _held_refund(api, "b")
    ok = await api.get("/v1/approvals?limit=1", headers=AUTH)
    assert len(ok.json()["approvals"]) == 1
    for bad in ("0", "501", "x"):
        assert (await api.get(f"/v1/approvals?limit={bad}", headers=AUTH)).status_code == 400


async def test_approve_updates_the_run_and_the_pending_list(api: httpx.AsyncClient) -> None:
    call_id = await _held_refund(api)
    resp = await api.post(f"/v1/calls/{call_id}/approve", headers=AUTH, json=REVIEW)
    assert resp.status_code == 200
    body = resp.json()
    assert (body["status"], body["reviewer"], body["review_reason"]) == (
        "approved",
        "dana",
        "damaged item",
    )
    assert body["decision"] == "require_approval"
    assert body["reviewed_at"].endswith("Z")
    call = (await api.get("/v1/runs/r1")).json()["calls"][1]
    assert (call["status"], call["reviewer"]) == ("approved", "dana")
    assert (await api.get("/v1/approvals", headers=AUTH)).json() == {"approvals": []}


async def test_deny_records_the_reason(api: httpx.AsyncClient) -> None:
    call_id = await _held_refund(api)
    resp = await api.post(f"/v1/calls/{call_id}/deny", headers=AUTH, json=REVIEW)
    assert resp.status_code == 200
    assert resp.json()["status"] == "denied"


async def test_deciding_twice_is_409(api: httpx.AsyncClient) -> None:
    call_id = await _held_refund(api)
    await api.post(f"/v1/calls/{call_id}/approve", headers=AUTH, json=REVIEW)
    for verb in ("approve", "deny"):
        resp = await api.post(f"/v1/calls/{call_id}/{verb}", headers=AUTH, json=REVIEW)
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "conflict"


async def test_a_blocked_or_allowed_call_cannot_be_decided(api: httpx.AsyncClient) -> None:
    blocked = await _check(api, "r9", "issue_refund", order_id="A-1", amount=250)
    assert blocked["decision"] == "block"
    allowed = await _check(api, "r9", "lookup_order", order_id="A-1")
    for call in (blocked, allowed):
        resp = await api.post(f"/v1/calls/{call['call_id']}/approve", headers=AUTH, json=REVIEW)
        assert resp.status_code == 409


async def test_unknown_call_is_404(api: httpx.AsyncClient) -> None:
    resp = await api.post("/v1/calls/call_missing/approve", headers=AUTH, json=REVIEW)
    assert resp.status_code == 404


@pytest.mark.parametrize(
    "body",
    [{}, {"reviewer": ""}, {"reviewer": "x" * 129}, {"reviewer": "d", "reason": "r" * 1001},
     {"reviewer": "d", "extra": 1}, {"reviewer": 5}],
)  # fmt: skip
async def test_bad_decision_bodies_are_400(api: httpx.AsyncClient, body: dict[str, Any]) -> None:
    call_id = await _held_refund(api)
    resp = await api.post(f"/v1/calls/{call_id}/approve", headers=AUTH, json=body)
    assert resp.status_code == 400
    assert (await api.get("/v1/runs/r1")).json()["calls"][1]["status"] == "pending_approval"


async def test_reason_is_optional(api: httpx.AsyncClient) -> None:
    call_id = await _held_refund(api)
    resp = await api.post(
        f"/v1/calls/{call_id}/approve", headers=AUTH, json={"reviewer": "d", "scope": "this_call"}
    )
    assert resp.status_code == 200
    assert resp.json()["review_reason"] == ""


async def test_approving_one_refund_does_not_release_another(api: httpx.AsyncClient) -> None:
    first = await _held_refund(api)
    second = await _held_refund(api)  # the same 250 refund again
    await api.post(f"/v1/calls/{first}/approve", headers=AUTH, json=REVIEW)
    calls = {c["call_id"]: c for c in (await api.get("/v1/runs/r1")).json()["calls"]}
    assert calls[first]["status"] == "approved"
    assert calls[second]["status"] == "pending_approval"
    assert [
        a["call_id"] for a in (await api.get("/v1/approvals", headers=AUTH)).json()["approvals"]
    ] == [second]
    # A third identical refund is still judged on its own: the loop guard now blocks it.
    third = await _check(api, "r1", "issue_refund", order_id="A-1001", amount=250)
    assert third["decision"] == "block"


async def test_an_approved_call_reports_its_result(api: httpx.AsyncClient) -> None:
    call_id = await _held_refund(api)
    await api.post(f"/v1/calls/{call_id}/approve", headers=AUTH, json=REVIEW)
    done = await api.post(
        f"/v1/calls/{call_id}/result", json={"status": "succeeded", "result": {"refund_id": "R1"}}
    )
    assert done.status_code == 204
    call = (await api.get("/v1/runs/r1")).json()["calls"][1]
    assert (call["status"], call["result"]) == ("succeeded", {"refund_id": "R1"})


async def test_a_pending_or_denied_call_cannot_report(api: httpx.AsyncClient) -> None:
    pending = await _held_refund(api, "p")
    denied = await _held_refund(api, "d")
    await api.post(f"/v1/calls/{denied}/deny", headers=AUTH, json=REVIEW)
    for call_id in (pending, denied):
        resp = await api.post(f"/v1/calls/{call_id}/result", json={"status": "succeeded"})
        assert resp.status_code == 409


async def test_agent_status_route_needs_no_token_and_hides_args(api: httpx.AsyncClient) -> None:
    call_id = await _held_refund(api)
    pending = await api.get(f"/v1/calls/{call_id}")
    assert pending.status_code == 200
    assert pending.json() == {"call_id": call_id, "status": "pending_approval", "reason": None}
    await api.post(f"/v1/calls/{call_id}/deny", headers=AUTH, json=REVIEW)
    denied = (await api.get(f"/v1/calls/{call_id}")).json()
    assert denied == {"call_id": call_id, "status": "denied", "reason": "damaged item"}
    assert (await api.get("/v1/calls/call_missing")).status_code == 404


async def test_run_view_shows_review_fields_as_null_until_decided(api: httpx.AsyncClient) -> None:
    await _held_refund(api)
    call = (await api.get("/v1/runs/r1")).json()["calls"][1]
    assert (call["reviewer"], call["review_reason"], call["reviewed_at"]) == (None, None, None)
