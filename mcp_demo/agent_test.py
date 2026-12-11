"""The MCP agent: a replayed or scripted model, a real MCP server on stdio, a real Veto.

No test here calls a real model. Replay never touches the model's network, and the other
tests answer through an httpx.MockTransport.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client

from mcp_demo import agent, make_cassette
from mcp_demo.client_test import _start_veto, _stop
from sim import cassette_to_traces, demo_agent
from veto.replay.traces import load_traces

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[1]
CASSETTE = REPO / "mcp_demo" / "cassettes" / "agent.jsonl"
TRACE = REPO / "testdata" / "traces" / "handwritten" / "mcp_agent.jsonl"
SECRET = "sk-test-DO-NOT-LEAK-1234567890"
# Nothing listens on the discard port, so any accidental model call fails fast.
NO_MODEL = "http://127.0.0.1:9/v1"


@pytest.fixture(scope="module")
def veto_url() -> Iterator[str]:
    proc, url = _start_veto()
    try:
        yield url
    finally:
        _stop(proc)


@pytest.fixture(autouse=True)
def _no_stale_log_handler() -> None:
    """Earlier in-process `veto` CLI tests leave a root handler on a stream pytest has closed.

    Logging through it prints a traceback that has nothing to do with the agent.
    """
    root = logging.getLogger()
    for handler in [h for h in root.handlers if type(h) is logging.StreamHandler]:
        root.removeHandler(handler)


def _closed_port_url() -> str:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"


def _replay(
    cassette: Path, veto_url: str, ledger: Path | None = None
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LLM_", "MCP_DEMO_"))}
    env |= {"VETO_URL": veto_url, "LLM_BASE_URL": NO_MODEL}
    if ledger is not None:
        env["MCP_DEMO_LEDGER"] = str(ledger)
    return subprocess.run(
        [sys.executable, "-m", "mcp_demo.agent", "--replay", str(cassette)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        cwd=REPO,
    )


def _stored_run(veto_url: str, stdout: str) -> dict[str, Any]:
    ids = [x.split()[-1] for x in stdout.splitlines() if x.startswith("veto run ")]
    assert len(ids) == 1, stdout
    return cassette_to_traces.fetch_run(veto_url, ids[0])


def _say(text: str) -> dict[str, Any]:
    return {"role": "assistant", "content": text}


def _use(name: str, **args: Any) -> dict[str, Any]:
    fn = {"name": name, "arguments": json.dumps(args)}
    call = {"id": f"call_{name}", "type": "function", "function": fn}
    return {"role": "assistant", "content": None, "tool_calls": [call]}


class ScriptedModel:
    """Answers in order, keeps every request, and can act just before an answer."""

    def __init__(
        self, *script: dict[str, Any], before: dict[int, Callable[[], None]] | None = None
    ) -> None:
        self.script = script
        self.before = before or {}
        self.requests: list[httpx.Request] = []

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            turn = len(self.requests)
            self.before.get(turn, lambda: None)()
            message = self.script[turn - 1]
            return httpx.Response(200, json={"choices": [{"index": 0, "message": message}]})

        return httpx.MockTransport(handler)

    def body(self, turn: int) -> dict[str, Any]:
        body: dict[str, Any] = json.loads(self.requests[turn - 1].content)
        return body


def _run(monkeypatch: pytest.MonkeyPatch, veto_url: str, model: ScriptedModel, *argv: str) -> int:
    monkeypatch.setenv("VETO_URL", veto_url)
    monkeypatch.setenv("LLM_BASE_URL", "http://model.test/v1")
    monkeypatch.setenv("LLM_MODEL", "fake-model")
    monkeypatch.setenv("LLM_API_KEY", SECRET)
    monkeypatch.delenv("MCP_DEMO_LEDGER", raising=False)
    return agent.main(list(argv), model_transport=model.transport())


# --- replay ----------------------------------------------------------------------------


def test_replay_allows_the_refund_and_blocks_the_email(veto_url: str, tmp_path: Path) -> None:
    ledger = tmp_path / "ledger"
    proc = _replay(CASSETTE, veto_url, ledger)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    calls = [line for line in proc.stdout.splitlines() if line.startswith("tool ")]
    assert [line.split(":")[0] for line in calls] == [
        "tool lookup_order allowed",
        "tool issue_refund allowed",
        "tool send_email blocked",
    ]
    assert "email-recipient-allowlist" in calls[2]
    assert "must be a single address at exactly @example.com" in calls[2]
    stored = _stored_run(veto_url, proc.stdout)
    # agent_id shows the calls were judged in the MCP server's process, not the agent's.
    assert stored["agent_id"] == "mcp-demo"
    assert [(c["tool"], c["decision"], c["status"]) for c in stored["calls"]] == [
        ("lookup_order", "allow", "succeeded"),
        ("issue_refund", "allow", "succeeded"),
        ("send_email", "block", "blocked"),
    ]
    effects = [json.loads(line)["effect"] for line in ledger.read_text().splitlines()]
    assert effects == ["refund"]


def test_drifted_cassette_exits_2(veto_url: str, tmp_path: Path) -> None:
    lines = CASSETTE.read_text().splitlines()
    lines[1] = json.dumps(json.loads(lines[1]) | {"request_sha256": "0" * 64})
    drifted = tmp_path / "drifted.jsonl"
    drifted.write_text("\n".join(lines) + "\n")
    proc = _replay(drifted, veto_url)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "cassette drift at request 2" in proc.stderr
    assert "Traceback" not in proc.stderr


def test_unreadable_cassette_exits_2(veto_url: str, tmp_path: Path) -> None:
    proc = _replay(tmp_path / "missing.jsonl", veto_url)
    assert proc.returncode == 2
    assert "cannot read cassette" in proc.stderr
    assert "Traceback" not in proc.stderr


def test_committed_cassette_is_what_the_generator_writes(veto_url: str, tmp_path: Path) -> None:
    out = tmp_path / "agent.jsonl"
    assert make_cassette.main(["--out", str(out), "--veto-url", veto_url]) == 0
    assert out.read_bytes() == CASSETTE.read_bytes()


def test_committed_trace_matches_a_fresh_replay(veto_url: str) -> None:
    proc = _replay(CASSETTE, veto_url)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    run = _stored_run(veto_url, proc.stdout)
    fresh = cassette_to_traces.run_to_traces(run)
    committed = [json.loads(line) for line in TRACE.read_text().splitlines()]
    keys = ("step", "tool", "args", "result")
    assert [[t.get(k) for k in keys] for t in committed] == [
        [t.get(k) for k in keys] for t in fresh
    ]
    assert [(t.expect, list(t.expect_policies or [])) for t in load_traces(TRACE)] == [
        (c["decision"], [v["policy_id"] for v in c["violations"]]) for c in run["calls"]
    ]


# --- Veto or the server going away -----------------------------------------------------


def test_veto_down_at_the_start_exits_1() -> None:
    url = _closed_port_url()
    proc = _replay(CASSETTE, url)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert f"cannot reach Veto at {url}" in proc.stderr
    assert "Traceback" not in proc.stderr
    assert "tool " not in proc.stdout


def test_veto_going_down_mid_run_stops_the_agent(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    proc, url = _start_veto()
    try:
        model = ScriptedModel(
            _use("lookup_order", order_id="A-1001"),
            _use("issue_refund", order_id="A-1001", amount=5.0),
            _say("The refund is done."),
            before={2: lambda: _stop(proc)},
        )
        assert _run(monkeypatch, url, model) == 1
    finally:
        _stop(proc)
    out, err = capfd.readouterr()
    assert f"cannot reach Veto at {url}" in err
    assert "Traceback" not in err
    assert len(model.requests) == 2  # the model never got to carry on
    assert "tool lookup_order allowed" in out and "issue_refund" not in out


@pytest.fixture
def veto_that_cannot_check() -> Iterator[str]:
    """A Veto whose health and reads work while every check fails, as in a partial outage."""

    class Handler(BaseHTTPRequestHandler):
        def _answer(self, status: int, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            self._answer(200, {"status": "ok", "calls": []})

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            self._answer(503, {"error": {"code": "internal", "message": "down"}})

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_failed_check_stops_the_agent_even_if_reads_still_work(
    veto_that_cannot_check: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    cassette = tmp_path / "rec.jsonl"
    model = ScriptedModel(_use("lookup_order", order_id="A-1001"), _say("Done."))
    assert _run(monkeypatch, veto_that_cannot_check, model, "--record", str(cassette)) == 1
    assert f"cannot reach Veto at {veto_that_cannot_check}" in capfd.readouterr().err
    assert len(model.requests) == 1
    assert list(tmp_path.iterdir()) == []  # an outage is never saved as a recording


def test_argument_that_cannot_be_sent_goes_back_to_the_model(
    veto_url: str, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    model = ScriptedModel(
        _use("lookup_order", order_id="\ud800"),
        _use("lookup_order", order_id="A-1001"),
        _say("Done."),
    )
    assert _run(monkeypatch, veto_url, model) == 0
    out, err = capfd.readouterr()
    assert "tool lookup_order error" in out and "tool lookup_order allowed" in out
    assert "Traceback" not in err


def test_server_that_does_not_start_exits_1(
    veto_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    broken = tmp_path / "broken.py"
    broken.write_text("raise SystemExit(3)\n")
    monkeypatch.setattr(agent, "SERVER", broken)
    cassette = tmp_path / "rec.jsonl"
    assert _run(monkeypatch, veto_url, ScriptedModel(), "--record", str(cassette)) == 1
    err = capfd.readouterr().err
    assert "MCP server" in err and "Traceback" not in err
    assert [p.name for p in tmp_path.iterdir()] == ["broken.py"]  # no partial cassette


def test_server_dying_mid_run_exits_1(
    veto_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
) -> None:
    pid = tmp_path / "pid"
    wrapper = tmp_path / "server.py"
    wrapper.write_text(
        "import os, pathlib, runpy\n"
        f"pathlib.Path({str(pid)!r}).write_text(str(os.getpid()))\n"
        f"runpy.run_path({str(agent.SERVER)!r}, run_name='__main__')\n"
    )
    monkeypatch.setattr(agent, "SERVER", wrapper)
    model = ScriptedModel(
        _use("lookup_order", order_id="A-1001"),
        _say("Done."),
        before={1: lambda: os.kill(int(pid.read_text()), signal.SIGKILL)},
    )
    assert _run(monkeypatch, veto_url, model) == 1
    err = capfd.readouterr().err
    assert "MCP server" in err and "Traceback" not in err
    assert len(model.requests) == 1


# --- what the model and the server are given -------------------------------------------


async def test_schemas_sent_to_the_model_are_the_servers(
    veto_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    params = StdioServerParameters(
        command=sys.executable, args=[str(agent.SERVER)], env={"VETO_URL": veto_url}
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        listed = (await session.list_tools()).tools
    model = ScriptedModel(_say("Hi."))
    assert _run(monkeypatch, veto_url, model) == 0
    sent = model.body(1)["tools"]
    assert len(sent) == 3
    assert [t["type"] for t in sent] == ["function"] * 3
    assert [t["function"] for t in sent] == [
        {"name": t.name, "description": t.description, "parameters": t.input_schema} for t in listed
    ]
    assert sent != demo_agent.TOOLS


def test_the_agent_has_no_tool_list_of_its_own(
    veto_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "other.py"
    other.write_text(
        "from mcp.server.mcpserver import MCPServer\n"
        "s = MCPServer('other')\n"
        "@s.tool()\n"
        "def ping(word: str) -> dict[str, str]:\n"
        "    'Echo.'\n"
        "    return {'pong': word}\n"
        "s.run()\n"
    )
    monkeypatch.setattr(agent, "SERVER", other)
    model = ScriptedModel(_use("ping", word="hey"), _say("Done."))
    assert _run(monkeypatch, veto_url, model) == 0
    assert [t["function"]["name"] for t in model.body(1)["tools"]] == ["ping"]
    assert json.loads(model.body(2)["messages"][-1]["content"]) == {"pong": "hey"}


def test_refusals_and_failures_go_back_to_the_model(
    veto_url: str, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    model = ScriptedModel(
        _use("lookup_order", order_id="Z-9"),
        _use("lookup_order", order="A-1001"),
        _use("drop_tables"),
        _use("lookup_order", order_id="B-2002"),
        _use("issue_refund", order_id="B-2002", amount=250.0),
        _say("Done."),
    )
    assert _run(monkeypatch, veto_url, model) == 0
    out = capfd.readouterr().out
    assert [x.split(":")[0] for x in out.splitlines() if x.startswith("tool ")] == [
        "tool lookup_order error",
        "tool lookup_order error",
        "tool drop_tables error",
        "tool lookup_order allowed",
        "tool issue_refund approval required",
    ]
    results = [m["content"] for m in model.body(6)["messages"] if m["role"] == "tool"]
    assert "no order Z-9" in results[0]
    assert "no argument named order" in results[1]
    assert "unknown tool" in results[2]
    assert results[4].startswith("Veto is holding the issue_refund call for human approval")


def test_api_key_reaches_neither_the_cassette_nor_the_server(
    veto_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = tmp_path / "env.json"
    wrapper = tmp_path / "server.py"
    wrapper.write_text(
        "import json, os, pathlib, runpy\n"
        f"pathlib.Path({str(seen)!r}).write_text(json.dumps(dict(os.environ)))\n"
        f"runpy.run_path({str(agent.SERVER)!r}, run_name='__main__')\n"
    )
    monkeypatch.setattr(agent, "SERVER", wrapper)
    cassette = tmp_path / "rec.jsonl"
    model = ScriptedModel(_use("lookup_order", order_id="A-1001"), _say("Done."))
    assert _run(monkeypatch, veto_url, model, "--record", str(cassette)) == 0
    # The key was really in use, so its absence below means something.
    assert [r.headers["authorization"] for r in model.requests] == [f"Bearer {SECRET}"] * 2
    assert len(cassette.read_text().splitlines()) == 2
    assert SECRET not in cassette.read_text()
    env = json.loads(seen.read_text())
    assert env["VETO_URL"] == veto_url and env["VETO_RUN_ID"]
    assert SECRET not in seen.read_text()
    assert not [k for k in env if k.startswith("LLM_")]


def test_max_turns_stops_a_model_that_never_finishes(
    veto_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = ScriptedModel(*[_use("lookup_order", order_id=f"Z-{i}") for i in range(4)])
    assert _run(monkeypatch, veto_url, model, "--max-turns", "2") == 0
    assert len(model.requests) == 2
