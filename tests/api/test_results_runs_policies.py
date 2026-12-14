import asyncio
import re
from typing import Any

import httpx
import pytest

from veto.engine import Engine

Z_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z")
LOOKUP = {"run_id": "run_1", "tool": "lookup_order", "args": {"order_id": "A-1001"}}
REFUND = {
    "run_id": "run_1",
    "tool": "issue_refund",
    "args": {"order_id": "A-1001", "amount": 42.5},
}


async def _check(client: httpx.AsyncClient, req: dict[str, Any]) -> dict[str, Any]:
    resp = await client.post("/v1/check", json=req)
    assert resp.status_code == 200
    body: dict[str, Any] = resp.json()
    return body


async def test_report_result_204_then_history_sees_success(client: httpx.AsyncClient) -> None:
    lookup = await _check(client, LOOKUP)
    resp = await client.post(
        f"/v1/calls/{lookup['call_id']}/result",
        json={"status": "succeeded", "result": {"order_id": "A-1001"}},
    )
    assert resp.status_code == 204
    assert resp.content == b""
    refund = await _check(client, REFUND)
    assert refund["decision"] == "allow"


async def test_result_defaults_to_empty_object(client: httpx.AsyncClient) -> None:
    lookup = await _check(client, LOOKUP)
    resp = await client.post(f"/v1/calls/{lookup['call_id']}/result", json={"status": "failed"})
    assert resp.status_code == 204
    call = (await client.get("/v1/runs/run_1")).json()["calls"][0]
    assert (call["status"], call["result"]) == ("failed", {})


async def test_report_unknown_call_404(client: httpx.AsyncClient) -> None:
    resp = await client.post("/v1/calls/call_nope/result", json={"status": "succeeded"})
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


async def test_report_blocked_call_409(client: httpx.AsyncClient) -> None:
    blocked = await _check(client, REFUND)
    assert blocked["decision"] == "block"
    resp = await client.post(f"/v1/calls/{blocked['call_id']}/result", json={"status": "succeeded"})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"


async def test_report_twice_409(client: httpx.AsyncClient) -> None:
    call = await _check(client, LOOKUP)
    url = f"/v1/calls/{call['call_id']}/result"
    assert (await client.post(url, json={"status": "succeeded"})).status_code == 204
    resp = await client.post(url, json={"status": "failed"})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"


async def test_concurrent_reports_one_wins(client: httpx.AsyncClient) -> None:
    call = await _check(client, LOOKUP)
    url = f"/v1/calls/{call['call_id']}/result"
    first, second = await asyncio.gather(
        client.post(url, json={"status": "succeeded", "result": {"who": "a"}}),
        client.post(url, json={"status": "failed", "result": {"who": "b"}}),
    )
    assert sorted([first.status_code, second.status_code]) == [204, 409]
    winner = first if first.status_code == 204 else second
    stored = (await client.get("/v1/runs/run_1")).json()["calls"][0]
    assert stored["result"] == ({"who": "a"} if winner is first else {"who": "b"})


@pytest.mark.parametrize(
    "body",
    [
        {"status": "done"},
        {},
        {"status": 1},
        {"status": "succeeded", "result": []},
        {"status": "succeeded", "extra": 1},
    ],
)
async def test_report_bad_status_400(client: httpx.AsyncClient, body: dict[str, Any]) -> None:
    call = await _check(client, LOOKUP)
    resp = await client.post(f"/v1/calls/{call['call_id']}/result", json=body)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_request"


async def test_report_hostile_body_is_400(client: httpx.AsyncClient) -> None:
    call = await _check(client, LOOKUP)
    resp = await client.post(
        f"/v1/calls/{call['call_id']}/result",
        content=b'{"status": "succeeded", "result": {"x": NaN}}',
    )
    assert resp.status_code == 400


async def test_get_run_shape_matches_spec(client: httpx.AsyncClient) -> None:
    await _check(client, {**LOOKUP, "agent_id": "support-bot"})
    lookup_id = (await client.get("/v1/runs/run_1")).json()["calls"][0]["call_id"]
    await client.post(
        f"/v1/calls/{lookup_id}/result",
        json={"status": "succeeded", "result": {"order_id": "A-1001"}},
    )
    await _check(client, REFUND)

    resp = await client.get("/v1/runs/run_1")
    assert resp.status_code == 200
    run = resp.json()
    assert set(run) == {"run_id", "agent_id", "started_at", "calls"}
    assert (run["run_id"], run["agent_id"]) == ("run_1", "support-bot")
    assert Z_TIMESTAMP.fullmatch(run["started_at"])
    assert [c["seq"] for c in run["calls"]] == [1, 2]

    keys = {
        "call_id",
        "seq",
        "tool",
        "args",
        "decision",
        "violations",
        "status",
        "result",
        "created_at",
        "reported_at",
        "latency_us",
        "reviewer",
        "review_reason",
        "reviewed_at",
    }
    done, second = run["calls"]
    assert set(done) == keys and set(second) == keys
    assert done["tool"] == "lookup_order"
    assert done["args"] == {"order_id": "A-1001"}
    assert (done["decision"], done["status"]) == ("allow", "succeeded")
    assert done["violations"] == []
    assert done["result"] == {"order_id": "A-1001"}
    assert Z_TIMESTAMP.fullmatch(done["created_at"])
    assert Z_TIMESTAMP.fullmatch(done["reported_at"])
    assert isinstance(done["latency_us"], int)
    # An allowed call that was never reported has no reported_at.
    assert (second["decision"], second["status"]) == ("allow", "allowed")
    assert second["reported_at"] is None


async def test_get_run_shows_violations_for_blocked_call(client: httpx.AsyncClient) -> None:
    await _check(client, REFUND)
    call = (await client.get("/v1/runs/run_1")).json()["calls"][0]
    assert (call["decision"], call["status"]) == ("block", "blocked")
    assert call["violations"][0]["policy_id"] == "refund-requires-order-lookup"
    assert set(call["violations"][0]) == {"policy_id", "effect", "message", "error", "fix"}


async def test_get_unknown_run_404(client: httpx.AsyncClient) -> None:
    resp = await client.get("/v1/runs/nope")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"


async def test_get_policies_shape(client: httpx.AsyncClient, engine: Engine) -> None:
    resp = await client.get("/v1/policies")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"version", "policies"}
    assert body["version"] == engine.policy_version
    assert len(body["policies"]) == len(engine.policies) > 0
    first, expected = body["policies"][0], engine.policies[0]
    assert set(first) == {
        "id",
        "description",
        "tools",
        "effect",
        "violation",
        "message",
        "locked",
    }
    assert first == {
        "id": expected.id,
        "description": expected.description,
        "tools": list(expected.tools),
        "effect": expected.effect,
        "violation": expected.violation,
        "message": expected.message,
        "locked": expected.locked,
    }


async def test_deeply_nested_args_are_refused_and_server_keeps_working(
    client: httpx.AsyncClient,
) -> None:
    depth = 900
    args = '{"a": ' + "[" * depth + "]" * depth + "}"
    body = f'{{"run_id": "deep", "tool": "t", "args": {args}}}'.encode()
    assert (await client.post("/v1/check", content=body)).status_code == 400
    assert (await client.get("/v1/runs/deep")).status_code == 404
    assert (await client.get("/healthz")).status_code == 200
