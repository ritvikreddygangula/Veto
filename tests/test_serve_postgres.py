"""veto serve --store postgres: restarts keep runs, and dropped connections recover."""

import os
import signal
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import AsyncIterator

import httpx
import psycopg
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import load_policies

URL = os.environ.get("VETO_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="VETO_TEST_DATABASE_URL not set")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _serve(port: int) -> subprocess.Popen[bytes]:
    assert URL
    cmd = [sys.executable, "-m", "veto.cli", "serve", "--addr", f"127.0.0.1:{port}"]
    proc = subprocess.Popen(
        [*cmd, "--store", "postgres", "--database-url", URL],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 15
    while True:
        try:
            httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=0.5)
            return proc
        except httpx.TransportError:
            if proc.poll() is not None or time.monotonic() > deadline:
                proc.kill()
                raise RuntimeError("veto serve did not start") from None
            time.sleep(0.1)


def _stop(proc: subprocess.Popen[bytes]) -> None:
    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise AssertionError("veto serve did not stop on SIGTERM") from None


@pytest.mark.integration
def test_runs_survive_a_server_restart() -> None:
    run_id = "restart-" + uuid.uuid4().hex
    port = _free_port()
    base = f"http://127.0.0.1:{port}"

    proc = _serve(port)
    try:
        lookup = httpx.post(
            f"{base}/v1/check",
            json={"run_id": run_id, "tool": "lookup_order", "args": {"order_id": "A-1"}},
        ).json()
        assert lookup["decision"] == "allow"
        reported = httpx.post(
            f"{base}/v1/calls/{lookup['call_id']}/result",
            json={"status": "succeeded", "result": {"order_id": "A-1"}},
        )
        assert reported.status_code == 204
    finally:
        _stop(proc)

    proc = _serve(port)
    try:
        run = httpx.get(f"{base}/v1/runs/{run_id}").json()
        assert [(c["tool"], c["status"]) for c in run["calls"]] == [("lookup_order", "succeeded")]
        refund = httpx.post(
            f"{base}/v1/check",
            json={
                "run_id": run_id,
                "tool": "issue_refund",
                "args": {"order_id": "A-1", "amount": 5},
            },
        ).json()
        assert (refund["decision"], refund["seq"]) == ("allow", 2)
    finally:
        _stop(proc)


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    from veto.state.postgres import PostgresStore

    assert URL
    app = create_app(
        Engine.from_policy_set(load_policies("policies")),
        PostgresStore(URL, application_name="veto-outage-test"),
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://t") as c,
    ):
        yield c


async def _drop_connections() -> int:
    assert URL
    async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
        cur = await conn.execute(
            "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity"
            " WHERE application_name = 'veto-outage-test'"
        )
        row = await cur.fetchone()
    assert row is not None
    return int(row[0])


async def test_dropped_connections_recover_without_errors(client: httpx.AsyncClient) -> None:
    body = {"run_id": "drop-" + uuid.uuid4().hex, "tool": "lookup_order", "args": {}}
    assert (await client.post("/v1/check", json=body)).status_code == 200
    assert await _drop_connections() >= 1
    assert (await client.get("/healthz")).status_code == 200
    assert (await client.post("/v1/check", json=body)).status_code == 200


async def test_database_gone_gives_clean_500_and_503() -> None:
    from veto.state.postgres import PostgresStore

    assert URL
    store = PostgresStore(URL)
    app = create_app(Engine.from_policy_set(load_policies("policies")), store)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://t") as c,
    ):
        await store.close()  # every request from here on finds no database
        health = await c.get("/healthz")
        resp = await c.post("/v1/check", json={"run_id": "gone", "tool": "t", "args": {}})
    assert health.status_code == 503
    assert resp.status_code == 500
    assert resp.json() == {"error": {"code": "internal", "message": "internal server error"}}
