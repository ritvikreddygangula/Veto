import json
import logging

import httpx
import pytest
from fake_store import FakeStore
from fastapi import FastAPI

from veto.api.app import create_app
from veto.engine import Engine
from veto.logging import JsonFormatter

REFUND = {
    "run_id": "run_9",
    "tool": "issue_refund",
    "args": {"order_id": "A-1", "amount": 42.5},
}


@pytest.fixture(autouse=True)
def _capture(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="veto.access")


def _access(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == "veto.access"]


async def test_access_log_line_for_check(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    resp = await client.post("/v1/check", json=REFUND)
    (record,) = _access(caplog)
    assert record.getMessage() == "request"
    assert record.levelno == logging.INFO
    assert record.method == "POST"  # type: ignore[attr-defined]
    assert record.path == "/v1/check"  # type: ignore[attr-defined]
    assert record.status == 200  # type: ignore[attr-defined]
    assert record.duration_ms >= 0  # type: ignore[attr-defined]
    assert record.run_id == "run_9"  # type: ignore[attr-defined]
    assert record.tool == "issue_refund"  # type: ignore[attr-defined]
    assert record.decision == resp.json()["decision"] == "block"  # type: ignore[attr-defined]
    assert record.policy_ids == ["refund-requires-order-lookup"]  # type: ignore[attr-defined]


async def test_access_log_is_one_json_line(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    await client.post("/v1/check", json=REFUND)
    line = JsonFormatter().format(_access(caplog)[0])
    assert "\n" not in line
    data = json.loads(line)
    assert data["logger"] == "veto.access"
    assert data["msg"] == "request"
    assert data["policy_ids"] == ["refund-requires-order-lookup"]
    assert data["status"] == 200


async def test_access_log_for_other_routes_has_no_check_fields(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    await client.get("/healthz")
    (record,) = _access(caplog)
    assert (record.method, record.path, record.status) == ("GET", "/healthz", 200)  # type: ignore[attr-defined]
    for name in ("run_id", "tool", "decision", "policy_ids"):
        assert not hasattr(record, name)


async def test_access_log_does_not_include_query_string(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    await client.get("/healthz?secret=1")
    assert _access(caplog)[0].path == "/healthz"  # type: ignore[attr-defined]


async def test_access_log_records_client_errors(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    await client.get("/nope")
    await client.post("/v1/check", content=b"{")
    await client.post("/v1/check", content=b"x" * 1_048_577)
    statuses = [r.status for r in _access(caplog)]  # type: ignore[attr-defined]
    assert statuses == [404, 400, 413]
    assert not any(hasattr(r, "run_id") for r in _access(caplog))


async def test_access_log_records_500(
    engine: Engine, store: FakeStore, caplog: pytest.LogCaptureFixture
) -> None:
    app: FastAPI = create_app(engine, store)

    @app.get("/t/boom")
    async def boom() -> None:
        raise RuntimeError("x")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        resp = await c.get("/t/boom")
    assert resp.status_code == 500
    (record,) = _access(caplog)
    assert record.status == 500  # type: ignore[attr-defined]
