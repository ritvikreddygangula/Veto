"""The setup page's snippets are cut out of the page and run, so they cannot go stale."""

import contextlib
import io
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from veto.cli import main
from veto.engine import Call, Engine, RunState
from veto.policy import load_policies

REPO = Path(__file__).resolve().parents[1]
PAGE = (REPO / "ui" / "src" / "pages" / "start.astro").read_text(encoding="utf-8")


def _block(label: str) -> str:
    found = re.search(rf"label: '{re.escape(label)}',(?: output: true,)? code: `(.*?)`", PAGE, re.S)
    assert found, label
    return found[1]


@pytest.fixture
def policies(tmp_path: Path) -> Path:
    shutil.copy(REPO / "policies" / "starter.yaml", tmp_path)
    (tmp_path / "mine.yaml").write_text(_block("policies/mine.yaml") + "\n")
    return tmp_path


def test_the_sample_rule_loads_and_fires_only_on_weekends(policies: Path) -> None:
    engine = Engine.from_policy_set(load_policies(str(policies)))
    for day, expected in ((4, "allow"), (5, "require_approval"), (6, "require_approval")):
        now = datetime(2026, 12, day, 12, tzinfo=UTC)  # Friday, Saturday, Sunday
        call = Call("r", "", "delete_record", {})
        assert engine.evaluate(call, RunState("r", now, [], []), now).decision == expected


def test_the_sample_trace_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    trace = tmp_path / "mine.jsonl"
    trace.write_text(_block("mine.jsonl") + "\n")
    assert main(["test", "--policies", str(REPO / "policies"), "--traces", str(trace)]) == 0
    assert "total: 1" in capsys.readouterr().out


@pytest.fixture
def veto_url() -> Iterator[str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cmd = [sys.executable, "-m", "veto.cli", "serve", "--addr", f"127.0.0.1:{port}"]
    proc = subprocess.Popen(
        [*cmd, "--store", "memory", "--policies", str(REPO / "policies")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(150):
            with contextlib.suppress(httpx.TransportError):
                httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=0.5)
                break
            time.sleep(0.1)
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=10)


@pytest.mark.integration
def test_the_python_example_prints_what_the_page_says(veto_url: str) -> None:
    code = _block("Python")
    assert "http://127.0.0.1:8080" in code
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(compile(code.replace("http://127.0.0.1:8080", veto_url), "page", "exec"), {})

    def without_id(text: str) -> str:
        return re.sub(r"call_\w+", "call_ID", text.strip())

    assert without_id(out.getvalue()) == without_id(_block("What it prints"))


def test_every_make_target_on_the_page_exists() -> None:
    targets = set(re.findall(r"^([\w-]+):", (REPO / "Makefile").read_text(), re.M))
    used = set(re.findall(r"\bmake ([a-z][\w-]*)", PAGE))
    assert used and used <= targets
