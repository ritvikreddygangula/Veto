"""Intent and feedback over HTTP, on the real engine and MemoryStore."""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.state.memory import MemoryStore

TOKEN = "admin-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
BASE = {"reviewer": "dana", "reason": "damaged item"}


@pytest.fixture
async def api(engine: Engine) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(
        engine, MemoryStore(), admin_token=TOKEN, feedback_redact=("card.number", "items.sku")
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


async def _held(api: httpx.AsyncClient, run: str = "r1", amount: float = 250, **extra: Any) -> str:
    look = await api.post(
        "/v1/check",
        json={
            "run_id": run,
            "agent_id": "bot",
            "tool": "lookup_order",
            "args": {"order_id": "A-1"},
        },
    )
    done = {"status": "succeeded", "result": {"order_id": "A-1"}}
    await api.post(f"/v1/calls/{look.json()['call_id']}/result", json=done)
    args = {"order_id": "A-1", "amount": amount, **extra}
    resp = await api.post(
        "/v1/check",
        json={"run_id": run, "agent_id": "bot", "tool": "issue_refund", "args": args},
    )
    assert resp.json()["decision"] == "require_approval"
    return str(resp.json()["call_id"])


async def _decide(
    api: httpx.AsyncClient, call_id: str, verb: str = "approve", **body: Any
) -> httpx.Response:
    return await api.post(f"/v1/calls/{call_id}/{verb}", headers=AUTH, json={**BASE, **body})


async def _held_status(api: httpx.AsyncClient, call_id: str) -> str:
    return str((await api.get(f"/v1/calls/{call_id}")).json()["status"])


async def _feedback(api: httpx.AsyncClient, query: str = "") -> list[dict[str, Any]]:
    resp = await api.get(f"/v1/feedback{query}", headers=AUTH)
    assert resp.status_code == 200
    rows: list[dict[str, Any]] = resp.json()["feedback"]
    return rows


async def test_a_bare_yes_or_no_is_refused_and_the_call_stays_held(api: httpx.AsyncClient) -> None:
    call_id = await _held(api)
    for verb in ("approve", "deny"):
        resp = await api.post(f"/v1/calls/{call_id}/{verb}", headers=AUTH, json=BASE)
        assert resp.status_code == 400 and "scope" in resp.json()["error"]["message"]
    assert await _held_status(api, call_id) == "pending_approval"
    assert await _feedback(api) == []


@pytest.mark.parametrize("scope", ["always", "", "THIS_CALL", None, 5])
async def test_an_unknown_scope_is_refused(api: httpx.AsyncClient, scope: Any) -> None:
    call_id = await _held(api)
    assert (await _decide(api, call_id, scope=scope)).status_code == 400
    assert await _held_status(api, call_id) == "pending_approval"


async def test_each_scope_is_stored_with_whether_it_may_teach(api: httpx.AsyncClient) -> None:
    one = await _held(api, "a")
    two = await _held(api, "b")
    three = await _held(api, "c")
    assert (await _decide(api, one, scope="this_call")).status_code == 200
    resp = await _decide(
        api, two, scope="category", conditions={"arg_max": {"amount": 500}, "agent_id": "bot"}
    )
    assert resp.status_code == 200
    assert (await _decide(api, three, "deny", scope="suggest")).status_code == 200
    rows = {r["call_id"]: r for r in await _feedback(api)}
    assert rows[one]["learnable"] is False and rows[one]["scope"] == "this_call"
    assert rows[two]["learnable"] is True
    assert rows[two]["conditions"] == {"arg_max": {"amount": 500.0}, "agent_id": "bot"}
    assert rows[three]["learnable"] is True and rows[three]["outcome"] == "denied"
    row = rows[two]
    assert (row["tool"], row["run_id"], row["agent_id"]) == ("issue_refund", "b", "bot")
    assert row["reviewer"] == "dana" and row["reason"] == "damaged item"
    assert row["policy_version"].startswith("sha256:")
    assert row["violations"][0]["policy_id"] == "refund-large-needs-approval"
    assert row["created_at"].endswith("Z") and row["feedback_id"]


@pytest.mark.parametrize(
    ("scope", "conditions"),
    [
        ("this_call", {"arg_max": {"amount": 500}}),
        ("suggest", {"agent_id": "bot"}),
        ("category", None),
        ("category", {}),
        ("category", {"arg_max": {"amount": 100}}),  # the call's amount is 250
        ("category", {"arg_max": {"quantity": 100}}),  # the call has no quantity
        ("category", {"agent_id": "other"}),
        ("category", {"arg_equals": {"amount": 251}}),
        ("category", {"colour": "red"}),
        ("category", {"arg_max": {"amount": True}}),
        ("category", {"arg_max": {f"a{i}": 1 for i in range(50)}}),
        ("category", "everything"),
    ],
)
async def test_an_intent_the_call_does_not_fit_is_refused_and_stores_nothing(
    api: httpx.AsyncClient, scope: str, conditions: Any
) -> None:
    call_id = await _held(api)
    body: dict[str, Any] = {"scope": scope}
    if conditions is not None:
        body["conditions"] = conditions
    resp = await _decide(api, call_id, **body)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] in ("invalid_intent", "invalid_request")
    assert await _held_status(api, call_id) == "pending_approval"
    assert await _feedback(api) == []


async def test_redacted_paths_never_reach_the_response_or_the_row(api: httpx.AsyncClient) -> None:
    call_id = await _held(
        api,
        card={"number": "4111-SECRET", "last4": "1111"},
        items=[{"sku": "SKU-SECRET", "qty": 1}, {"sku": "SKU-SECRET-2", "qty": 2}],
    )
    await _decide(api, call_id, scope="suggest")
    listing = await api.get("/v1/feedback", headers=AUTH)
    (row,) = listing.json()["feedback"]
    assert row["args"]["card"] == {"last4": "1111"}
    assert row["args"]["items"] == [{"qty": 1}, {"qty": 2}]
    assert "4111" not in listing.text and "SKU-SECRET" not in listing.text


async def test_deciding_twice_is_409_and_leaves_one_row(api: httpx.AsyncClient) -> None:
    call_id = await _held(api)
    assert (await _decide(api, call_id, scope="suggest")).status_code == 200
    assert (await _decide(api, call_id, "deny", scope="this_call")).status_code == 409
    assert len(await _feedback(api)) == 1


async def test_an_unknown_call_is_404(api: httpx.AsyncClient) -> None:
    assert (await _decide(api, "call_nope", scope="suggest")).status_code == 404


async def test_a_successful_tool_adds_no_feedback(api: httpx.AsyncClient) -> None:
    call_id = await _held(api)
    await _decide(api, call_id, scope="this_call")
    done = {"status": "succeeded", "result": {"refund_id": "R1"}}
    assert (await api.post(f"/v1/calls/{call_id}/result", json=done)).status_code == 204
    assert len(await _feedback(api)) == 1  # the decision, and nothing for the success


async def test_feedback_is_admin_only(engine: Engine) -> None:
    app = create_app(engine, MemoryStore())  # no admin token configured
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        assert (await c.get("/v1/feedback", headers=AUTH)).status_code == 503
    app = create_app(engine, MemoryStore(), admin_token=TOKEN)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        assert (await c.get("/v1/feedback")).status_code == 401
        assert (
            await c.get("/v1/feedback", headers={"Authorization": "Bearer x"})
        ).status_code == 401


async def test_feedback_can_be_filtered_and_limited(api: httpx.AsyncClient) -> None:
    for run, scope in (("a", "this_call"), ("b", "suggest"), ("c", "suggest")):
        await _decide(api, await _held(api, run), scope=scope)
    assert len(await _feedback(api, "?scope=suggest")) == 2
    assert len(await _feedback(api, "?tool=issue_refund")) == 3
    assert await _feedback(api, "?tool=send_email") == []
    assert len(await _feedback(api, "?limit=1")) == 1
    for bad in ("?scope=bogus", "?limit=0", "?limit=501", "?limit=x"):
        assert (await api.get(f"/v1/feedback{bad}", headers=AUTH)).status_code == 400
