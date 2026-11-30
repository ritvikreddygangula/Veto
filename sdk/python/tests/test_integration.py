"""veto-guard against a real `veto serve` subprocess. Skipped when the server is not installed."""

import importlib.util
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from veto_guard import Veto, VetoUnavailable

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        importlib.util.find_spec("veto") is None, reason="the veto server package is not installed"
    ),
]

REPO = Path(__file__).resolve().parents[3]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _start_server() -> tuple[subprocess.Popen[bytes], str]:
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    cmd = [sys.executable, "-m", "veto.cli", "serve", "--addr", f"127.0.0.1:{port}"]
    proc = subprocess.Popen(
        [*cmd, "--policies", str(REPO / "policies")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 15
    while True:
        try:
            httpx.get(f"{url}/healthz", timeout=0.5)
            return proc, url
        except httpx.TransportError:
            if proc.poll() is not None or time.monotonic() > deadline:
                proc.kill()
                raise RuntimeError("veto serve did not start") from None
            time.sleep(0.1)


def _stop(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@pytest.fixture(scope="module")
def server_url() -> Iterator[str]:
    proc, url = _start_server()
    try:
        yield url
    finally:
        _stop(proc)


def test_example_shows_three_outcomes(server_url: str) -> None:
    proc = subprocess.run(
        [sys.executable, str(REPO / "examples" / "support_agent.py")],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "VETO_URL": server_url},
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = proc.stdout.splitlines()[1:]
    assert [line.split(":")[0] for line in lines] == [
        "lookup_order allowed",
        "issue_refund allowed",
        "issue_refund approval required",
        "send_email blocked",
        "issue_refund blocked",
    ]
    assert "email-recipient-allowlist" in lines[3]
    assert "refund-requires-order-lookup" in lines[4]


def test_example_exits_1_when_server_is_down() -> None:
    proc = subprocess.run(
        [sys.executable, str(REPO / "examples" / "support_agent.py")],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "VETO_URL": f"http://127.0.0.1:{_free_port()}"},
    )
    assert proc.returncode == 1
    assert "cannot reach Veto" in proc.stdout
    assert "Traceback" not in proc.stderr


def test_guard_against_real_server_records_history(server_url: str) -> None:
    with Veto(server_url, agent_id="it", timeout=2.0) as veto:
        run = veto.start_run()

        @run.guard
        def lookup_order(order_id: str) -> dict[str, str]:
            return {"order_id": order_id}

        @run.guard
        def issue_refund(order_id: str, amount: float) -> dict[str, float]:
            return {"amount": amount}

        lookup_order("A-1")
        assert issue_refund("A-1", 20) == {"amount": 20}

        stored = httpx.get(f"{server_url}/v1/runs/{run.run_id}").json()
    assert stored["agent_id"] == "it"
    assert [(c["tool"], c["decision"], c["status"]) for c in stored["calls"]] == [
        ("lookup_order", "allow", "succeeded"),
        ("issue_refund", "allow", "succeeded"),
    ]
    assert stored["calls"][0]["result"] == {"order_id": "A-1"}


def test_retried_check_with_same_key_is_recorded_once(server_url: str) -> None:
    with Veto(server_url, timeout=2.0) as veto:
        run = veto.start_run()
        first = run.check("lookup_order", {"order_id": "A-1"}, idempotency_key="k")
        again = run.check("lookup_order", {"order_id": "A-1"}, idempotency_key="k")
    assert first.call_id == again.call_id
    stored = httpx.get(f"{server_url}/v1/runs/{run.run_id}").json()
    assert len(stored["calls"]) == 1


def test_guard_fails_closed_when_server_stops() -> None:
    proc, url = _start_server()
    with Veto(url, timeout=2.0) as veto:
        run = veto.start_run()
        ran: list[bool] = []

        @run.guard
        def lookup_order(order_id: str) -> None:
            ran.append(True)

        lookup_order("A-1")
        _stop(proc)
        with pytest.raises(VetoUnavailable):
            lookup_order("A-2")
    assert ran == [True]


def test_results_the_server_would_refuse_still_record_success(server_url: str) -> None:
    hostile = ["a\x00b", 2**70, "\ud800", "x" * 1_100_000]
    with Veto(server_url, timeout=2.0) as veto:
        run = veto.start_run()

        @run.guard
        def lookup_order(order_id: str, payload: int) -> object:
            return hostile[payload]

        for i in range(len(hostile)):
            assert lookup_order("A-1", i) is hostile[i]
    stored = httpx.get(f"{server_url}/v1/runs/{run.run_id}").json()
    assert [c["status"] for c in stored["calls"]] == ["succeeded"] * len(hostile)
