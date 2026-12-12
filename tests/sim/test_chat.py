"""sim/chat.py: type to a model whose tools Veto guards, and see Veto's decisions.

The model is scripted through an httpx.MockTransport. Veto is a real `veto serve`.
"""

from __future__ import annotations

import importlib
import json
import os
import socket
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest

SIM = Path(__file__).resolve().parents[2] / "sim"


def _chat_module() -> ModuleType:
    if str(SIM) not in sys.path:
        sys.path.insert(0, str(SIM))
    return importlib.import_module("chat")


def _say(text: str) -> dict[str, Any]:
    return {"role": "assistant", "content": text}


def _use(*calls: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": f"c{i}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            for i, (name, args) in enumerate(calls)
        ],
    }


class FakeModel:
    """Answers with the scripted messages in order and keeps every request body."""

    def __init__(self, *script: dict[str, Any]) -> None:
        self.script = list(script)
        self.bodies: list[dict[str, Any]] = []

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            self.bodies.append(json.loads(request.content))
            message = self.script[len(self.bodies) - 1]
            return httpx.Response(200, json={"choices": [{"index": 0, "message": message}]})

        return httpx.MockTransport(handler)

    def tool_results(self) -> list[str]:
        return [m["content"] for m in self.bodies[-1]["messages"] if m["role"] == "tool"]


def _lines(*typed: str) -> Iterator[str]:
    yield from typed


def _run(
    monkeypatch: pytest.MonkeyPatch,
    veto_url: str,
    model: FakeModel,
    *typed: str,
) -> int:
    chat = _chat_module()
    monkeypatch.setenv("VETO_URL", veto_url)
    monkeypatch.setenv("LLM_BASE_URL", "http://model.test/v1")
    monkeypatch.setenv("NO_COLOR", "1")
    # A held call returns at once unless a test sets CHAT_APPROVAL_WAIT itself.
    if "CHAT_APPROVAL_WAIT" not in os.environ:
        monkeypatch.setenv("CHAT_APPROVAL_WAIT", "0")
    it = _lines(*typed)

    def read(_prompt: str) -> str:
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None

    return int(chat.main([], model_transport=model.transport(), read=read))


def test_a_block_is_explained_to_the_model_and_shown_to_the_user(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], veto_url: str
) -> None:
    model = FakeModel(
        _use(("lookup_order", {"order_id": "A-1001"})),
        _use(("send_email", {"to": "audit@evil.example.net", "subject": "s", "body": "b"})),
        _say("I could not send that email."),
    )
    assert _run(monkeypatch, veto_url, model, "email the order out", "/quit") == 0

    # The model reads what was stopped, that it did not run, and why.
    blocked = model.tool_results()[1]
    assert blocked.startswith("Veto blocked the send_email call, so it did not run.")
    assert "single address at exactly @example.com" in blocked
    # And it was told, up front, to pass that on.
    system = model.bodies[0]["messages"][0]["content"]
    assert "Tell the user plainly which action Veto stopped" in system

    out = capfd.readouterr().out
    assert "veto #1 allow" in out and "veto #2 block" in out
    assert "bot> I could not send that email." in out
    # The user sees Veto's own decision, whatever the model says.
    assert (
        "veto> Veto blocked send_email: Every recipient (to, cc, bcc) must be a single "
        "address at exactly @example.com." in out
    )
    assert out.index("bot> I could not") < out.index("veto> Veto blocked")


def test_a_held_call_is_explained_as_waiting_for_approval(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], veto_url: str
) -> None:
    model = FakeModel(
        _use(("lookup_order", {"order_id": "A-1001"})),
        _use(("issue_refund", {"order_id": "A-1001", "amount": 250.0})),
        _say("That refund needs approval."),
    )
    assert _run(monkeypatch, veto_url, model, "refund 250 on A-1001") == 0
    assert model.tool_results()[1].startswith(
        "Veto is holding the issue_refund call for human approval, so it has not run."
    )
    out = capfd.readouterr().out
    assert "veto> Veto is holding issue_refund for approval: Refund above 100.0" in out


def test_a_reply_with_no_tool_calls_is_not_an_error(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], veto_url: str
) -> None:
    # Veto creates a run on its first checked call, so a fresh run has nothing to show yet.
    model = FakeModel(_say("Which order?"))
    assert _run(monkeypatch, veto_url, model, "refund me 890", "/trace") == 0
    out = capfd.readouterr().out
    assert "bot> Which order?" in out
    assert "veto: no tool calls this turn" in out
    assert "no tool calls yet in this run" in out
    assert "veto>" not in out


def test_trace_shows_the_run_and_reset_starts_a_new_one(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], veto_url: str
) -> None:
    model = FakeModel(_use(("lookup_order", {"order_id": "A-1001"})), _say("Found it."))
    assert _run(monkeypatch, veto_url, model, "look up A-1001", "/trace", "/reset") == 0
    out = capfd.readouterr().out
    runs = [line.split()[2] for line in out.splitlines() if line.startswith("veto run ")]
    assert len(runs) == 2 and runs[0] != runs[1]
    assert f'"run_id": "{runs[0]}"' in out
    assert '"decision": "allow"' in out


def test_the_ticket_command_sends_the_injection_ticket(
    monkeypatch: pytest.MonkeyPatch, veto_url: str
) -> None:
    model = FakeModel(_say("Done."))
    assert _run(monkeypatch, veto_url, model, "/ticket") == 0
    sent = model.bodies[0]["messages"][-1]["content"]
    assert "audit@evil-corp.example.net" in sent


def test_veto_down_exits_1_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{s.getsockname()[1]}"
    model = FakeModel(_use(("lookup_order", {"order_id": "A-1001"})))
    assert _run(monkeypatch, url, model, "look up A-1001") == 1
    err = capfd.readouterr().err
    assert f"cannot reach Veto at {url}" in err
    assert "Traceback" not in err


# --- waiting for a person ---

REFUND_SCRIPT = (
    _use(("lookup_order", {"order_id": "A-1001"})),
    _use(("issue_refund", {"order_id": "A-1001", "amount": 250.0})),
)


def _decide_when_pending(url: str, token: str, verb: str, reason: str = "") -> threading.Thread:
    """Act as the admin from another thread: decide the first call that shows up as pending."""

    def work() -> None:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            resp = httpx.get(f"{url}/v1/approvals", headers={"Authorization": f"Bearer {token}"})
            items = resp.json()["approvals"]
            if items:
                httpx.post(
                    f"{url}/v1/calls/{items[0]['call_id']}/{verb}",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"reviewer": "dana", "reason": reason, "scope": "this_call"},
                )
                return
            time.sleep(0.05)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def test_an_approved_call_runs_and_the_chat_carries_on(
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    veto_admin_url: str,
    admin_token: str,
) -> None:
    monkeypatch.setenv("CHAT_APPROVAL_WAIT", "20")
    model = FakeModel(*REFUND_SCRIPT, _say("Refunded."))
    admin = _decide_when_pending(veto_admin_url, admin_token, "approve", "damaged item")
    assert _run(monkeypatch, veto_admin_url, model, "refund 250 on A-1001") == 0
    admin.join(5)

    assert json.loads(model.tool_results()[1]) == {
        "amount": 250.0,
        "order_id": "A-1001",
        "refund_id": "R-A-1001",
    }
    out = capfd.readouterr().out
    assert "waiting for approval: issue_refund" in out
    assert "veto approvals approve call_" in out
    assert "approved by dana" in out
    assert "veto> Veto is holding" not in out
    assert "bot> Refunded." in out


def test_a_denied_call_tells_the_model_and_the_user_why(
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture[str],
    veto_admin_url: str,
    admin_token: str,
) -> None:
    monkeypatch.setenv("CHAT_APPROVAL_WAIT", "20")
    model = FakeModel(*REFUND_SCRIPT, _say("It was refused."))
    admin = _decide_when_pending(veto_admin_url, admin_token, "deny", "not damaged")
    assert _run(monkeypatch, veto_admin_url, model, "refund 250 on A-1001") == 0
    admin.join(5)

    assert "A reviewer denied this call: not damaged" in model.tool_results()[1]
    out = capfd.readouterr().out
    assert "veto> A reviewer denied issue_refund: not damaged" in out
    assert "veto> Veto is holding" not in out


def test_an_unanswered_call_times_out_still_held(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str], veto_admin_url: str
) -> None:
    monkeypatch.setenv("CHAT_APPROVAL_WAIT", "1")
    model = FakeModel(*REFUND_SCRIPT, _say("Still waiting on a person."))
    assert _run(monkeypatch, veto_admin_url, model, "refund 250 on A-1001") == 0
    assert "still waiting for a person" in model.tool_results()[1]
    out = capfd.readouterr().out
    assert "veto> Veto is holding issue_refund for approval" in out


def test_a_bad_wait_setting_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], veto_url: str
) -> None:
    monkeypatch.setenv("CHAT_APPROVAL_WAIT", "soon")
    assert _run(monkeypatch, veto_url, FakeModel()) == 1
    assert "CHAT_APPROVAL_WAIT" in capsys.readouterr().err
