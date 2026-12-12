import json
from typing import Any

import httpx
import pytest

from veto.cli import main

TOKEN = "tok-123"
A, B = "sha256:aaaaaaaaaaaa", "sha256:bbbbbbbbbbbb"
REPORT = {
    "version": B,
    "checks": 7,
    "disagreements": 2,
    "by_rule": {"refund-held": 2},
    "by_change": {"require_approval -> allow": 2},
    "first_at": "2026-12-15T10:00:00Z",
    "last_at": "2026-12-15T10:05:00Z",
    "truncated": False,
    "samples": [
        {
            "call_id": "call_9",
            "run_id": "r9",
            "tool": "refund",
            "active_decision": "require_approval",
            "candidate_decision": "allow",
            "active_rules": ["refund-held"],
            "candidate_rules": [],
            "at": "2026-12-15T10:05:00Z",
        }
    ],
}
STATE = {"candidate": B, "active": A, "report": REPORT}


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VETO_ADMIN_TOKEN", TOKEN)
    monkeypatch.setenv("VETO_URL", "http://veto.test")


def _serve(
    monkeypatch: pytest.MonkeyPatch, routes: dict[tuple[str, str], Any]
) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        answer = routes.get((request.method, request.url.path))
        if answer is None:
            return httpx.Response(
                404, json={"error": {"code": "not_found", "message": "no such version"}}
            )
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    monkeypatch.setattr("veto.approvals_cli._transport", httpx.MockTransport(handler))
    return seen


def test_set_sends_the_version_and_the_actor(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _serve(monkeypatch, {("POST", "/v1/shadow"): {"candidate": B}})
    assert main(["shadow", "set", B, "--actor", "dana"]) == 0
    assert json.loads(seen[0].content) == {"version": B, "actor": "dana"}
    assert B in capsys.readouterr().out


def test_clear_sends_null(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _serve(monkeypatch, {("POST", "/v1/shadow"): {"candidate": None}})
    assert main(["shadow", "clear", "--actor", "dana"]) == 0
    assert json.loads(seen[0].content) == {"version": None, "actor": "dana"}


def test_report_prints_counts_rules_and_samples(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, {("GET", "/v1/shadow"): STATE})
    assert main(["shadow", "report"]) == 0
    out = capsys.readouterr().out
    assert f"candidate {B}" in out and f"active {A}" in out
    assert "7 checks" in out and "2 disagreements" in out
    assert "require_approval -> allow" in out and "refund-held" in out
    assert "call_9" in out and "r9" in out


def test_report_with_a_version_asks_for_it(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _serve(monkeypatch, {("GET", "/v1/shadow"): STATE})
    assert main(["shadow", "report", "--version", B]) == 0
    assert seen[0].url.params["version"] == B


def test_report_json_is_the_servers_answer(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, {("GET", "/v1/shadow"): STATE})
    assert main(["shadow", "report", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == STATE


def test_report_with_no_candidate(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, {("GET", "/v1/shadow"): {"candidate": None, "active": A, "report": None}})
    assert main(["shadow", "report"]) == 0
    assert "no candidate" in capsys.readouterr().out


def test_missing_token_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("VETO_ADMIN_TOKEN")
    assert main(["shadow", "report"]) == 2
    assert capsys.readouterr().err.startswith("veto shadow:")


def test_an_unknown_version_exits_1_with_the_prefix(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, {})
    assert main(["shadow", "set", "sha256:nope"]) == 1
    assert capsys.readouterr().err.startswith("veto shadow: 404")
