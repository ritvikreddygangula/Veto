"""loadtest/run.sh must never report success when requests fail."""

import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _docker_ok() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        shutil.which("k6") is None and not _docker_ok(), reason="needs k6 or Docker"
    ),
]


def test_run_fails_when_every_request_fails() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        dead = s.getsockname()[1]  # closed when the block ends: nothing listens there
    label = "test-dead-port"
    proc = subprocess.run(
        ["loadtest/run.sh"],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120,
        env={
            **os.environ,
            "BASE_URL": f"http://127.0.0.1:{dead}",
            "RATE": "5",
            "DURATION": "2s",
            "LABEL": label,
        },
    )
    (REPO / "loadtest" / "results" / f"{label}.json").unlink(missing_ok=True)
    assert proc.returncode != 0, proc.stdout[-500:] + proc.stderr[-500:]
    assert "failed" in proc.stderr.lower()
