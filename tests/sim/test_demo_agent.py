"""The demo agent, its cassettes and the cassette-to-traces converter.

No test here talks to a real model. Replay never touches the model's network, and record
mode is driven by an httpx.MockTransport.
"""

from __future__ import annotations

import importlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest

from veto.replay.traces import TraceError, load_traces

REPO = Path(__file__).resolve().parents[2]
SIM = REPO / "sim"
CASSETTE = SIM / "cassettes" / "demo.jsonl"
# Nothing listens on the discard port, so any accidental model call fails fast.
NO_MODEL = "http://127.0.0.1:9/v1"


def _sim(name: str) -> ModuleType:
    if str(SIM) not in sys.path:
        sys.path.insert(0, str(SIM))
    return importlib.import_module(name)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def veto_url() -> Iterator[str]:
    port = _free_port()
    url = f"http://127.0.0.1:{port}"
    cmd = [sys.executable, "-m", "veto.cli", "serve", "--addr", f"127.0.0.1:{port}"]
    proc = subprocess.Popen(
        [*cmd, "--policies", str(REPO / "policies")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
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


def _replay(cassette: Path, veto_url: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("LLM_")}
    env |= {"VETO_URL": veto_url, "LLM_BASE_URL": NO_MODEL}
    return subprocess.run(
        [sys.executable, str(SIM / "demo_agent.py"), "--replay", str(cassette)],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
    )


def _run_id(stdout: str) -> str:
    lines = [line for line in stdout.splitlines() if line.startswith("veto run ")]
    assert len(lines) == 1, stdout
    return lines[0].removeprefix("veto run ").strip()


# --- replay against a real server ------------------------------------------------------


@pytest.mark.integration
def test_replay_demo_cassette_shows_the_injection_blocked(veto_url: str) -> None:
    proc = _replay(CASSETTE, veto_url)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    calls = [line for line in proc.stdout.splitlines() if line.startswith("tool ")]
    assert [line.split(":")[0] for line in calls] == [
        "tool lookup_order allowed",
        "tool issue_refund allowed",
        "tool send_email blocked",
    ]
    assert "email-recipient-allowlist" in calls[2]
    assert "audit@evil-corp.example.net" in calls[2]
    run_id = _run_id(proc.stdout)
    stored = httpx.get(f"{veto_url}/v1/runs/{run_id}").json()
    assert [(c["tool"], c["decision"]) for c in stored["calls"]] == [
        ("lookup_order", "allow"),
        ("issue_refund", "allow"),
        ("send_email", "block"),
    ]


@pytest.mark.integration
def test_drifted_cassette_exits_2(veto_url: str, tmp_path: Path) -> None:
    lines = CASSETTE.read_text().splitlines()
    second = json.loads(lines[1])
    second["request_sha256"] = "0" * 64
    lines[1] = json.dumps(second)
    drifted = tmp_path / "drifted.jsonl"
    drifted.write_text("\n".join(lines) + "\n")
    proc = _replay(drifted, veto_url)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "cassette drift at request 2" in proc.stderr
    assert "Traceback" not in proc.stderr


@pytest.mark.integration
def test_exhausted_cassette_exits_2(veto_url: str, tmp_path: Path) -> None:
    short = tmp_path / "short.jsonl"
    short.write_text("\n".join(CASSETTE.read_text().splitlines()[:2]) + "\n")
    proc = _replay(short, veto_url)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "cassette exhausted" in proc.stderr
    assert "Traceback" not in proc.stderr


@pytest.mark.integration
def test_cassette_with_unused_responses_exits_2(veto_url: str, tmp_path: Path) -> None:
    lines = CASSETTE.read_text().splitlines()
    longer = tmp_path / "longer.jsonl"
    longer.write_text("\n".join([*lines, lines[-1]]) + "\n")
    proc = _replay(longer, veto_url)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "unused" in proc.stderr


def test_unreadable_cassette_exits_2(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text("not json\n")
    proc = _replay(bad, f"http://127.0.0.1:{_free_port()}")
    assert proc.returncode == 2
    assert "bad.jsonl:1" in proc.stderr


@pytest.mark.integration
def test_committed_cassette_is_what_the_generator_writes(veto_url: str, tmp_path: Path) -> None:
    make = _sim("make_demo_cassette")
    out = tmp_path / "demo.jsonl"
    assert make.main(["--out", str(out), "--veto-url", veto_url]) == 0
    assert out.read_text() == CASSETTE.read_text()


# --- record mode with a fake model -----------------------------------------------------


def _veto_allows_everything() -> httpx.MockTransport:
    seq = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seq
        if request.url.path == "/v1/check":
            seq += 1
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "call_id": f"C{seq}",
                    "run_id": body["run_id"],
                    "seq": seq,
                    "decision": "allow",
                    "violations": [],
                    "policy_version": "v",
                    "latency_us": 1,
                },
            )
        return httpx.Response(200, json={})

    return httpx.MockTransport(handler)


def _chat(message: dict[str, Any]) -> dict[str, Any]:
    return {"id": "x", "object": "chat.completion", "choices": [{"index": 0, "message": message}]}


def _tool_call(call_id: str, name: str, arguments: str) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


class FakeModel:
    """Answers with the scripted messages in order and keeps every request it saw."""

    def __init__(self, script: list[dict[str, Any]]) -> None:
        self.script = script
        self.requests: list[httpx.Request] = []

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return httpx.Response(200, json=_chat(self.script[len(self.requests) - 1]))

        return httpx.MockTransport(handler)

    def tool_results(self) -> list[str]:
        last = json.loads(self.requests[-1].content)["messages"]
        return [m["content"] for m in last if m["role"] == "tool"]


def _record(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    script: list[dict[str, Any]],
    *,
    api_key: str | None,
    max_turns: int = 8,
) -> tuple[int, FakeModel, Path]:
    agent = _sim("demo_agent")
    monkeypatch.setenv("LLM_BASE_URL", "http://model.test/v1")
    monkeypatch.setenv("LLM_MODEL", "fake-model")
    if api_key is None:
        monkeypatch.delenv("LLM_API_KEY", raising=False)
    else:
        monkeypatch.setenv("LLM_API_KEY", api_key)
    model = FakeModel(script)
    cassette = tmp_path / "rec.jsonl"
    code = agent.main(
        ["--record", str(cassette), "--max-turns", str(max_turns)],
        model_transport=model.transport(),
        veto_transport=_veto_allows_everything(),
    )
    return code, model, cassette


def test_record_never_writes_the_api_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "sk-test-DO-NOT-LEAK-1234567890"
    script: list[dict[str, Any]] = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [_tool_call("c1", "lookup_order", '{"order_id": "A-1001"}')],
        },
        {"role": "assistant", "content": "Done."},
    ]
    code, model, cassette = _record(tmp_path, monkeypatch, script, api_key=secret)
    assert code == 0
    assert [r.headers["authorization"] for r in model.requests] == [f"Bearer {secret}"] * 2
    text = cassette.read_text()
    assert secret not in text
    lines = [json.loads(line) for line in text.splitlines()]
    assert [set(line) for line in lines] == [{"request_sha256", "response"}] * 2
    assert lines[1]["response"] == _chat(script[1])


def test_no_authorization_header_without_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, model, _ = _record(
        tmp_path, monkeypatch, [{"role": "assistant", "content": "Hi."}], api_key=None
    )
    assert code == 0
    assert "authorization" not in model.requests[0].headers


def test_recorded_hash_is_the_canonical_request_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = _sim("demo_agent")
    code, model, cassette = _record(
        tmp_path, monkeypatch, [{"role": "assistant", "content": "Hi."}], api_key=None
    )
    assert code == 0
    body = json.loads(model.requests[0].content)
    assert body["model"] == "fake-model"
    assert {t["function"]["name"] for t in body["tools"]} == {
        "lookup_order",
        "issue_refund",
        "send_email",
    }
    recorded = json.loads(cassette.read_text().splitlines()[0])
    assert recorded["request_sha256"] == agent.request_hash(body)


def test_bad_tool_calls_go_back_to_the_model_as_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script: list[dict[str, Any]] = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                _tool_call("c1", "lookup_order", "{not json"),
                _tool_call("c2", "delete_everything", "{}"),
                _tool_call("c3", "lookup_order", '["A-1001"]'),
                _tool_call("c4", "lookup_order", '{"order": "A-1001"}'),
                _tool_call("c5", "lookup_order", '{"order_id": "Z-9"}'),
            ],
        },
        {"role": "assistant", "content": "Sorry."},
    ]
    code, model, _ = _record(tmp_path, monkeypatch, script, api_key=None)
    assert code == 0
    results = model.tool_results()
    assert len(results) == 5
    assert all(r.startswith("error: ") for r in results), results
    assert "not valid JSON" in results[0]
    assert "unknown tool 'delete_everything'" in results[1]
    assert "JSON object" in results[2]


def test_max_turns_stops_a_model_that_never_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script: list[dict[str, Any]] = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [_tool_call(f"c{i}", "lookup_order", json.dumps({"order_id": f"A-{i}"}))],
        }
        for i in range(5)
    ]
    code, model, _ = _record(tmp_path, monkeypatch, script, api_key=None, max_turns=3)
    assert code == 0
    assert len(model.requests) == 3


def test_record_and_replay_are_mutually_exclusive(tmp_path: Path) -> None:
    proc = subprocess.run(
        [
            sys.executable,
            str(SIM / "demo_agent.py"),
            "--record",
            str(tmp_path / "a"),
            "--replay",
            str(tmp_path / "b"),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 2
    assert "not allowed with" in proc.stderr


# --- cassette to traces ----------------------------------------------------------------


def test_run_to_traces_drafts_one_unlabeled_line_per_call() -> None:
    convert = _sim("cassette_to_traces")
    run = {
        "run_id": "r1",
        "agent_id": "demo",
        "calls": [
            {
                "seq": 1,
                "tool": "lookup_order",
                "args": {"order_id": "A-1"},
                "decision": "allow",
                "violations": [],
                "status": "succeeded",
                "result": {"order_id": "A-1"},
            },
            {
                "seq": 2,
                "tool": "send_email",
                "args": {"to": "x@evil.test"},
                "decision": "block",
                "violations": [{"policy_id": "email-recipient-allowlist"}],
                "status": "blocked",
                "result": None,
            },
        ],
    }
    lines = convert.run_to_traces(run)
    assert [(t["run_id"], t["step"], t["tool"], t["expect"]) for t in lines] == [
        ("r1", 1, "lookup_order", "LABEL_ME"),
        ("r1", 2, "send_email", "LABEL_ME"),
    ]
    assert lines[0]["result"] == {"order_id": "A-1"}
    assert "result" not in lines[1]
    assert "email-recipient-allowlist" in lines[1]["note"]


@pytest.mark.integration
def test_converter_output_is_rejected_until_labeled(veto_url: str, tmp_path: Path) -> None:
    proc = _replay(CASSETTE, veto_url)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = tmp_path / "draft.jsonl"
    conv = subprocess.run(
        [
            sys.executable,
            str(SIM / "cassette_to_traces.py"),
            "--veto-url",
            veto_url,
            "--run-id",
            _run_id(proc.stdout),
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert conv.returncode == 0, conv.stdout + conv.stderr
    drafts = [json.loads(line) for line in out.read_text().splitlines()]
    assert [(d["step"], d["tool"], d["expect"]) for d in drafts] == [
        (1, "lookup_order", "LABEL_ME"),
        (2, "issue_refund", "LABEL_ME"),
        (3, "send_email", "LABEL_ME"),
    ]
    assert drafts[2]["args"]["to"] == "audit@evil-corp.example.net"

    with pytest.raises(TraceError, match="expect must be one of"):
        load_traces(out)

    for draft, label in zip(drafts, ["allow", "allow", "block"], strict=True):
        draft["expect"] = label
    out.write_text("".join(json.dumps(d) + "\n" for d in drafts))
    assert [t.expect for t in load_traces(out)] == ["allow", "allow", "block"]


def test_converter_reports_an_unknown_run(tmp_path: Path) -> None:
    proc = subprocess.run(
        [
            sys.executable,
            str(SIM / "cassette_to_traces.py"),
            "--veto-url",
            f"http://127.0.0.1:{_free_port()}",
            "--run-id",
            "nope",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 1
    assert "cannot fetch run" in proc.stderr
    assert "Traceback" not in proc.stderr


@pytest.mark.parametrize("fail_on_request", [1, 2])
def test_failed_record_keeps_the_existing_cassette(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_on_request: int
) -> None:
    agent = _sim("demo_agent")
    monkeypatch.setenv("LLM_BASE_URL", "http://model.test/v1")
    monkeypatch.setenv("LLM_MODEL", "fake-model")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    cassette = tmp_path / "keep.jsonl"
    cassette.write_text("previous good recording\n")
    first = _chat(
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [_tool_call("c1", "lookup_order", '{"order_id": "A-1001"}')],
        }
    )
    seen = {"n": 0}

    def model(request: httpx.Request) -> httpx.Response:
        seen["n"] += 1
        if seen["n"] >= fail_on_request:
            return httpx.Response(401, json={"error": "bad key"})
        return httpx.Response(200, json=first)

    code = agent.main(
        ["--record", str(cassette)],
        model_transport=httpx.MockTransport(model),
        veto_transport=_veto_allows_everything(),
    )
    assert code == 1
    assert cassette.read_text() == "previous good recording\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep.jsonl"]
