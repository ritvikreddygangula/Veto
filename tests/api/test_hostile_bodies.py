"""Bodies found in review that used to be stored and then break reads of the run.

Each case must be refused with 400, and the run must stay readable afterwards.
Runs against the real MemoryStore, which copies what it stores.
"""

from collections.abc import AsyncIterator

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.state.memory import MemoryStore

HOSTILE_ARGS = {
    "overflow_float": '{"x": 1e400}',
    "negative_overflow_float": '{"x": -1e999}',
    "nested_600": '{"x": ' + "[" * 600 + "]" * 600 + "}",
    "nested_65": '{"x": ' + "[" * 65 + "]" * 65 + "}",
    "lone_surrogate": '{"x": "\\ud800"}',
    "lone_surrogate_key": '{"\\udfff": 1}',
    "nul_in_string": '{"x": "a\\u0000b"}',
}


@pytest.fixture
async def live(engine: Engine) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(
        app=create_app(engine, MemoryStore()), raise_app_exceptions=False
    )
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


async def _post(c: httpx.AsyncClient, path: str, body: str) -> httpx.Response:
    return await c.post(path, content=body, headers={"content-type": "application/json"})


@pytest.mark.parametrize("args", HOSTILE_ARGS.values(), ids=HOSTILE_ARGS.keys())
async def test_hostile_check_args_are_400_and_run_stays_readable(
    live: httpx.AsyncClient, args: str
) -> None:
    ok = await _post(live, "/v1/check", '{"run_id": "h", "tool": "lookup_order", "args": {}}')
    assert ok.status_code == 200
    resp = await _post(live, "/v1/check", '{"run_id": "h", "tool": "t", "args": ' + args + "}")
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"]["code"] == "invalid_request"
    run = await live.get("/v1/runs/h")
    assert run.status_code == 200
    assert len(run.json()["calls"]) == 1


@pytest.mark.parametrize("result", HOSTILE_ARGS.values(), ids=HOSTILE_ARGS.keys())
async def test_hostile_results_are_400_and_run_stays_readable(
    live: httpx.AsyncClient, result: str
) -> None:
    call = (await _post(live, "/v1/check", '{"run_id": "h", "tool": "lookup_order"}')).json()
    resp = await _post(
        live,
        f"/v1/calls/{call['call_id']}/result",
        '{"status": "succeeded", "result": ' + result + "}",
    )
    assert resp.status_code == 400, resp.text
    run = await live.get("/v1/runs/h")
    assert run.status_code == 200
    assert run.json()["calls"][0]["status"] == "allowed"


async def test_lone_surrogate_in_agent_id_is_400(live: httpx.AsyncClient) -> None:
    resp = await _post(live, "/v1/check", '{"run_id": "h", "tool": "t", "agent_id": "\\ud800"}')
    assert resp.status_code == 400


async def test_duplicate_keys_are_400(live: httpx.AsyncClient) -> None:
    """A proxy reading the first `tool` and Veto reading the last would see different calls."""
    resp = await _post(live, "/v1/check", '{"run_id": "h", "tool": "t", "tool": "lookup_order"}')
    assert resp.status_code == 400
    assert "duplicate key" in resp.json()["error"]["message"]


async def test_nesting_at_the_limit_is_accepted(live: httpx.AsyncClient) -> None:
    body = '{"run_id": "h", "tool": "t", "args": {"x": ' + "[" * 62 + "]" * 62 + "}}"
    assert (await _post(live, "/v1/check", body)).status_code == 200
