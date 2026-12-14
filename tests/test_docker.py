"""Build the Docker image, run it, and check health, a decision, the warning and SIGTERM."""

import os
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator

import httpx
import pytest

pytestmark = pytest.mark.integration

IMAGE = "veto:dev"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _docker_available() -> bool:
    if os.environ.get("VETO_SKIP_DOCKER") == "1":
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


if not _docker_available():
    pytest.skip("docker not available (or VETO_SKIP_DOCKER=1)", allow_module_level=True)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _docker(*args: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


@pytest.fixture(scope="module")
def image() -> str:
    build = _docker("build", "-t", IMAGE, ROOT, timeout=900)
    assert build.returncode == 0, build.stderr[-2000:]
    return IMAGE


@pytest.fixture
def container(image: str) -> Iterator[tuple[str, str]]:
    name = f"veto-test-{uuid.uuid4().hex[:12]}"
    port = _free_port()
    try:
        run = _docker("run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:8080", image)
        assert run.returncode == 0, run.stderr
        yield name, f"http://127.0.0.1:{port}"
    finally:
        _docker("rm", "-f", name)


def _wait_healthy(url: str, timeout: float = 30.0) -> httpx.Response:
    deadline = time.monotonic() + timeout
    while True:
        try:
            resp = httpx.get(url, timeout=1.0)
            if resp.status_code == 200:
                return resp
        except httpx.TransportError:
            pass
        if time.monotonic() > deadline:
            raise TimeoutError(f"{url} not healthy after {timeout}s")
        time.sleep(0.2)


def test_image_serves_checks_and_stops_on_sigterm(container: tuple[str, str]) -> None:
    name, base = container
    assert _wait_healthy(f"{base}/healthz").json() == {"status": "ok", "mode": "enforce"}

    # Policies are baked into the image: a refund with no lookup is blocked.
    refund = httpx.post(
        f"{base}/v1/check",
        json={"run_id": "r1", "tool": "issue_refund", "args": {"order_id": "A-1", "amount": 10}},
    )
    assert refund.status_code == 200
    assert refund.json()["decision"] == "block"

    uid = _docker("exec", name, "id", "-u")
    assert uid.returncode == 0, uid.stderr
    assert uid.stdout.strip() not in ("", "0")

    # The container binds 0.0.0.0, so veto warns that the API is unauthenticated.
    logs = _docker("logs", name)
    assert "unauthenticated" in (logs.stdout + logs.stderr).lower()

    started = time.monotonic()
    stop = _docker("stop", "-t", "10", name, timeout=30)
    elapsed = time.monotonic() - started
    assert stop.returncode == 0, stop.stderr
    # docker stop sends SIGKILL after 10 s; well under that means SIGTERM reached veto.
    assert elapsed < 8, f"docker stop took {elapsed:.1f}s"
    exit_code = _docker("inspect", "-f", "{{.State.ExitCode}}", name).stdout.strip()
    assert exit_code != "137", "container was SIGKILLed"
    assert "Application shutdown complete" in _docker("logs", name).stderr
