"""The API over the real MemoryStore, including concurrency at the HTTP level."""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.state.memory import MemoryStore


@pytest.fixture
async def live(engine: Engine) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(engine, MemoryStore())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


def _check(run_id: str, tool: str, **args: object) -> dict[str, object]:
    return {"run_id": run_id, "tool": tool, "args": args}


async def test_spec_walkthrough_over_http(live: httpx.AsyncClient) -> None:
    lookup = (await live.post("/v1/check", json=_check("w", "lookup_order", order_id="A-1"))).json()
    assert lookup["decision"] == "allow"
    report = await live.post(
        f"/v1/calls/{lookup['call_id']}/result", json={"status": "succeeded", "result": {}}
    )
    assert report.status_code == 204
    refund = await live.post(
        "/v1/check", json=_check("w", "issue_refund", order_id="A-1", amount=42.5)
    )
    assert refund.json()["decision"] == "allow"
    run = (await live.get("/v1/runs/w")).json()
    assert [c["tool"] for c in run["calls"]] == ["lookup_order", "issue_refund"]
    fresh = await live.post(
        "/v1/check", json=_check("other", "issue_refund", order_id="A-1", amount=42.5)
    )
    assert fresh.json()["decision"] == "block"


async def test_fifty_concurrent_checks_over_http(live: httpx.AsyncClient) -> None:
    responses = await asyncio.gather(
        *(
            live.post("/v1/check", json=_check("c", "lookup_order", order_id=f"A-{i}"))
            for i in range(50)
        )
    )
    assert sorted(r.json()["seq"] for r in responses) == list(range(1, 51))
    run = (await live.get("/v1/runs/c")).json()
    assert [c["seq"] for c in run["calls"]] == list(range(1, 51))


async def test_concurrent_reports_one_wins_over_http(live: httpx.AsyncClient) -> None:
    call = (await live.post("/v1/check", json=_check("r", "lookup_order", order_id="A-1"))).json()
    url = f"/v1/calls/{call['call_id']}/result"
    first, second = await asyncio.gather(
        live.post(url, json={"status": "succeeded", "result": {"n": 1}}),
        live.post(url, json={"status": "failed", "result": {"n": 2}}),
    )
    assert sorted([first.status_code, second.status_code]) == [204, 409]
    stored = (await live.get("/v1/runs/r")).json()["calls"][0]
    winner = first if first.status_code == 204 else second
    assert stored["status"] == ("succeeded" if winner is first else "failed")


async def test_concurrent_idempotent_retries_over_http(live: httpx.AsyncClient) -> None:
    body = {**_check("i", "lookup_order", order_id="A-1"), "idempotency_key": "k1"}
    responses = await asyncio.gather(*(live.post("/v1/check", json=body) for _ in range(10)))
    assert len({r.json()["call_id"] for r in responses}) == 1
    assert len((await live.get("/v1/runs/i")).json()["calls"]) == 1
