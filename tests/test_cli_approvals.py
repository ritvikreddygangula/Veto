import json
from typing import Any

import httpx
import pytest

from veto.cli import main

TOKEN = "tok-123"
PENDING = {
    "approvals": [
        {
            "call_id": "call_AAA",
            "run_id": "r1",
            "tool": "issue_refund",
            "args": {"order_id": "A-1001", "amount": 250, "note": "x" * 200},
            "violations": [
                {
                    "policy_id": "refund-large-needs-approval",
                    "effect": "require_approval",
                    "message": "Refund above 100.0 requires approval.",
                    "error": False,
                }
            ],
            "created_at": "2026-12-12T10:00:00Z",
        },
        {
            "call_id": "call_BBB",
            "run_id": "r2",
            "tool": "send_email",
            "args": {"to": "a@b.c"},
            "violations": [],
            "created_at": "2026-12-12T10:05:00Z",
        },
    ]
}


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VETO_ADMIN_TOKEN", TOKEN)
    monkeypatch.setenv("VETO_URL", "http://veto.test")
    monkeypatch.setattr("veto.approvals_cli._transport", None, raising=False)


def _serve(monkeypatch: pytest.MonkeyPatch, handler: Any) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)  # type: ignore[no-any-return]

    monkeypatch.setattr("veto.approvals_cli._transport", httpx.MockTransport(wrapped))
    return seen


def test_list_prints_one_line_per_call_oldest_first(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _serve(monkeypatch, lambda r: httpx.Response(200, json=PENDING))
    assert main(["approvals", "list"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 2
    assert out[0].startswith("call_AAA") and "issue_refund" in out[0] and "amount=250" in out[0]
    assert "Refund above 100.0 requires approval." in out[0]
    assert out[1].startswith("call_BBB")
    assert len(out[0]) < 300  # a long argument is cut, not dumped
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert str(seen[0].url) == "http://veto.test/v1/approvals"


def test_list_when_nothing_is_pending(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, lambda r: httpx.Response(200, json={"approvals": []}))
    assert main(["approvals", "list"]) == 0
    assert capsys.readouterr().out.strip() == "no pending approvals"


@pytest.mark.parametrize(("verb", "past"), [("approve", "approved"), ("deny", "denied")])
def test_approve_and_deny_send_reviewer_and_reason(
    verb: str, past: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    body = {"call_id": "call_AAA", "tool": "issue_refund", "status": past}
    seen = _serve(monkeypatch, lambda r: httpx.Response(200, json=body))
    argv = ["approvals", verb, "call_AAA", "--scope", "this_call"]
    argv += ["--reviewer", "dana", "--reason", "damaged"]
    code = main(argv)
    assert code == 0
    (req,) = seen
    assert req.method == "POST" and req.url.path == f"/v1/calls/call_AAA/{verb}"
    assert json.loads(req.content) == {
        "reviewer": "dana",
        "reason": "damaged",
        "scope": "this_call",
    }
    assert req.headers["authorization"] == f"Bearer {TOKEN}"
    assert f"{past} call_AAA" in capsys.readouterr().out


def test_reviewer_defaults_to_the_os_user(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("getpass.getuser", lambda: "ritvik")
    seen = _serve(monkeypatch, lambda r: httpx.Response(200, json={"status": "approved"}))
    assert main(["approvals", "approve", "call_AAA", "--scope", "this_call"]) == 0
    assert json.loads(seen[0].content) == {
        "reviewer": "ritvik",
        "reason": "",
        "scope": "this_call",
    }


def test_a_conflict_prints_the_servers_message_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    err = {"error": {"code": "conflict", "message": "call is not pending approval"}}
    _serve(monkeypatch, lambda r: httpx.Response(409, json=err))
    assert main(["approvals", "approve", "call_AAA", "--scope", "this_call"]) == 1
    stderr = capsys.readouterr().err
    assert "409" in stderr and "call is not pending approval" in stderr


def test_a_wrong_token_exits_1_without_echoing_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    err = {"error": {"code": "unauthorized", "message": "missing or wrong admin token"}}
    _serve(monkeypatch, lambda r: httpx.Response(401, json=err))
    assert main(["approvals", "list"]) == 1
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err
    assert "401" in captured.err


def test_a_disabled_server_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    err = {
        "error": {
            "code": "admin_disabled",
            "message": "admin endpoints are off: set VETO_ADMIN_TOKEN",
        }
    }
    _serve(monkeypatch, lambda r: httpx.Response(503, json=err))
    assert main(["approvals", "list"]) == 1
    assert "admin endpoints are off" in capsys.readouterr().err


def test_a_missing_token_exits_2_without_a_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("VETO_ADMIN_TOKEN")
    seen = _serve(monkeypatch, lambda r: httpx.Response(200, json={}))
    assert main(["approvals", "list"]) == 2
    assert seen == []
    assert "VETO_ADMIN_TOKEN" in capsys.readouterr().err


def test_an_unreachable_server_is_one_line_not_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    _serve(monkeypatch, refuse)
    assert main(["approvals", "list"]) == 1
    err = capsys.readouterr().err
    assert "cannot reach http://veto.test" in err and "Traceback" not in err
    assert len(err.strip().splitlines()) == 1


def test_a_non_json_answer_is_reported_not_crashed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, lambda r: httpx.Response(200, text="<html>proxy</html>"))
    assert main(["approvals", "list"]) == 1
    assert "unexpected" in capsys.readouterr().err


def test_the_token_is_not_a_flag() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["approvals", "list", "--token", "x"])
    assert exc.value.code == 2


def test_approve_needs_a_call_id() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["approvals", "approve"])
    assert exc.value.code == 2


def test_a_decision_without_a_scope_is_refused_before_any_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _serve(monkeypatch, lambda r: httpx.Response(200, json={}))
    with pytest.raises(SystemExit) as exit_:
        main(["approvals", "approve", "call_AAA"])
    assert exit_.value.code == 2
    assert seen == []


def test_category_conditions_are_sent_as_the_server_expects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _serve(monkeypatch, lambda r: httpx.Response(200, json={"status": "approved"}))
    argv = ["approvals", "approve", "call_AAA", "--scope", "category", "--reviewer", "d"]
    argv += ["--max", "amount=500", "--max", "qty=3.5", "--equals", "reason=damaged"]
    argv += ["--equals", "express=true", "--equals", "n=2", "--agent", "support-bot"]
    assert main(argv) == 0
    assert json.loads(seen[0].content) == {
        "reviewer": "d",
        "reason": "",
        "scope": "category",
        "conditions": {
            "arg_max": {"amount": 500, "qty": 3.5},
            "arg_equals": {"reason": "damaged", "express": True, "n": 2},
            "agent_id": "support-bot",
        },
    }


@pytest.mark.parametrize(
    "extra",
    [
        ["--scope", "this_call", "--max", "amount=5"],
        ["--scope", "suggest", "--equals", "a=b"],
        ["--scope", "suggest", "--agent", "bot"],
        ["--scope", "category", "--max", "amount=abc"],
        ["--scope", "category", "--max", "amount"],
        ["--scope", "category", "--equals", "=x"],
        ["--scope", "category"],
    ],
)
def test_conditions_that_cannot_work_exit_2_without_a_request(
    extra: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _serve(monkeypatch, lambda r: httpx.Response(200, json={}))
    assert main(["approvals", "approve", "call_AAA", *extra]) == 2
    assert seen == []
    assert "veto approvals" in capsys.readouterr().err


def test_a_refused_intent_shows_the_servers_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    err = {
        "error": {"code": "invalid_intent", "message": "the conditions do not describe this call"}
    }
    _serve(monkeypatch, lambda r: httpx.Response(400, json=err))
    argv = ["approvals", "approve", "call_AAA", "--scope", "category", "--max", "amount=1"]
    assert main(argv) == 1
    assert "do not describe this call" in capsys.readouterr().err
