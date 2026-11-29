import os
import signal
import socket
import subprocess
import sys
import time

import httpx
import pytest

pytestmark = pytest.mark.integration

VETO = [sys.executable, "-m", "veto.cli"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_healthy(url: str, timeout: float = 10.0) -> httpx.Response:
    deadline = time.monotonic() + timeout
    while True:
        try:
            return httpx.get(url, timeout=0.5)
        except httpx.TransportError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


def test_serve_answers_healthz_and_stops_on_sigterm() -> None:
    port = _free_port()
    proc = subprocess.Popen(
        [*VETO, "serve", "--addr", f"127.0.0.1:{port}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "VETO_ADDR": ""},
    )
    try:
        resp = _wait_healthy(f"http://127.0.0.1:{port}/healthz")
        assert resp.json() == {"status": "ok"}
        proc.send_signal(signal.SIGTERM)
        # uvicorn shuts down gracefully, then re-raises SIGTERM so the exit status
        # tells the supervisor which signal stopped it (D-010).
        assert proc.wait(timeout=5) in (0, -signal.SIGTERM)
        assert proc.stderr is not None
        assert "Application shutdown complete" in proc.stderr.read().decode()
    finally:
        if proc.poll() is None:
            proc.kill()


def test_serve_port_in_use_exits_nonzero() -> None:
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        port = held.getsockname()[1]
        proc = subprocess.run(
            [*VETO, "serve", "--addr", f"127.0.0.1:{port}"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    assert proc.returncode == 1  # spec section 13: only 0, 1, 2 are defined
    assert "Traceback" not in proc.stderr
    assert "address already in use" in proc.stderr.lower()


def test_serve_warns_when_binding_non_loopback() -> None:
    port = _free_port()
    proc = subprocess.Popen([*VETO, "serve", "--addr", f"0.0.0.0:{port}"], stderr=subprocess.PIPE)
    try:
        _wait_healthy(f"http://127.0.0.1:{port}/healthz")
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=5)
        assert proc.stderr is not None
        assert "unauthenticated" in proc.stderr.read().decode().lower()
    finally:
        if proc.poll() is None:
            proc.kill()
