"""A real `veto serve` on a free port, shared by the sim tests."""

from __future__ import annotations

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

REPO = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


ADMIN_TOKEN = "chat-test-admin-token"


@pytest.fixture(scope="module")
def admin_token() -> str:
    return ADMIN_TOKEN


@pytest.fixture(scope="module")
def veto_url() -> Iterator[str]:
    yield from _serve({})


@pytest.fixture(scope="module")
def veto_admin_url() -> Iterator[str]:
    """A `veto serve` that has an admin token, so held calls can be approved."""
    yield from _serve({"VETO_ADMIN_TOKEN": ADMIN_TOKEN})


def _serve(extra_env: dict[str, str]) -> Iterator[str]:
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    cmd = [sys.executable, "-m", "veto.cli", "serve", "--addr", f"127.0.0.1:{port}"]
    proc = subprocess.Popen(
        [*cmd, "--policies", str(REPO / "policies")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env={**os.environ, **extra_env},
    )
    try:
        deadline = time.monotonic() + 15
        while True:
            try:
                httpx.get(f"{url}/healthz", timeout=0.5)
                break
            except httpx.TransportError:
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("veto serve did not start") from None
                time.sleep(0.1)
        yield url
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
