"""`veto auto`: modes, limits, activations and an on-demand pass (D-051 to D-054)."""

import json
from typing import Any

import httpx
import pytest

from veto.cli import main

TOKEN = "tok-123"


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VETO_ADMIN_TOKEN", TOKEN)
    monkeypatch.setenv("VETO_URL", "http://veto.test")
    monkeypatch.setenv("USER", "dana")
    monkeypatch.setenv("LOGNAME", "dana")


def _setting(mode: str = "manual", limits: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "tool": "refund",
        "mode": mode,
        "limits": limits or {},
        "updated_by": None if mode == "manual" else "dana",
        "updated_at": None if mode == "manual" else "2026-12-12T10:00:00Z",
    }


FULL = {
    "equals": {"category": ["damaged"]},
    "ceilings": {"amount": 300},
    "min_feedback": 5,
    "min_checks": 50,
    "min_shadow_minutes": 60,
    "watch_minutes": 120,
    "min_watch_calls": 20,
    "max_error_rate": 0.2,
    "max_mix_shift": 0.3,
}


def _serve(
    monkeypatch: pytest.MonkeyPatch, routes: dict[tuple[str, str], Any]
) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        answer = routes.get((request.method, request.url.path))
        if answer is None:
            return httpx.Response(404, json={"error": {"code": "not_found", "message": "nope"}})
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    monkeypatch.setattr("veto.approvals_cli._transport", httpx.MockTransport(handler))
    return seen


def _sent(seen: list[httpx.Request], method: str) -> list[dict[str, Any]]:
    return [json.loads(r.content) for r in seen if r.method == method]


def test_set_sends_the_mode_and_the_limits(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _serve(
        monkeypatch,
        {
            ("GET", "/v1/auto/refund"): _setting(),
            ("PUT", "/v1/auto/refund"): _setting("bounded", FULL),
        },
    )
    argv = ["auto", "set", "refund", "--mode", "bounded", "--equals", "category=damaged,defective",
            "--ceiling", "amount=300", "--min-checks", "10", "--max-error-rate", "0.1"]  # fmt: skip
    assert main(argv) == 0
    (body,) = _sent(seen, "PUT")
    assert body["mode"] == "bounded" and body["actor"]
    assert body["limits"] == {
        "equals": {"category": ["damaged", "defective"]},
        "ceilings": {"amount": 300},
        "min_checks": 10,
        "max_error_rate": 0.1,
    }
    out = capsys.readouterr().out
    assert "refund" in out and "bounded" in out


def test_set_without_limit_flags_keeps_the_stored_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _serve(
        monkeypatch,
        {
            ("GET", "/v1/auto/refund"): _setting("suggest", FULL),
            ("PUT", "/v1/auto/refund"): _setting("bounded", FULL),
        },
    )
    assert main(["auto", "set", "refund", "--mode", "bounded"]) == 0
    assert _sent(seen, "PUT")[0]["limits"] == FULL


def test_a_flag_overrides_only_what_it_names(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _serve(
        monkeypatch,
        {
            ("GET", "/v1/auto/refund"): _setting("suggest", FULL),
            ("PUT", "/v1/auto/refund"): _setting("bounded", FULL),
        },
    )
    assert main(["auto", "set", "refund", "--mode", "bounded", "--ceiling", "amount=200"]) == 0
    assert _sent(seen, "PUT")[0]["limits"] == {**FULL, "ceilings": {"amount": 200}}


@pytest.mark.parametrize(
    "extra",
    [
        ["--equals", "category"],
        ["--equals", "=x"],
        ["--ceiling", "amount=lots"],
        ["--ceiling", "amount"],
        ["--min-feedback", "2"],
        ["--min-checks", "ten"],
        ["--max-error-rate", "2"],
        [],  # bounded with nothing to bound it
    ],
)
def test_set_refuses_bad_input_before_sending(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], extra: list[str]
) -> None:
    seen = _serve(monkeypatch, {("GET", "/v1/auto/refund"): _setting()})
    assert main(["auto", "set", "refund", "--mode", "bounded", *extra]) == 2
    assert _sent(seen, "PUT") == [] and "veto auto" in capsys.readouterr().err


def test_a_server_refusal_is_printed_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    refusal = httpx.Response(400, json={"error": {"code": "invalid_request", "message": "no"}})
    _serve(
        monkeypatch, {("GET", "/v1/auto/refund"): _setting(), ("PUT", "/v1/auto/refund"): refusal}
    )
    assert main(["auto", "set", "refund", "--mode", "suggest"]) == 1
    assert "invalid_request" in capsys.readouterr().err


def test_list_and_show_describe_the_limits(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(
        monkeypatch,
        {
            ("GET", "/v1/auto"): {"tools": [_setting("bounded", FULL)]},
            ("GET", "/v1/auto/refund"): _setting("bounded", FULL),
        },
    )
    assert main(["auto", "list"]) == 0
    out = capsys.readouterr().out
    assert "refund" in out and "bounded" in out and "category" in out and "300" in out
    assert main(["auto", "show", "refund"]) == 0
    shown = capsys.readouterr().out
    for word in ("bounded", "category", "damaged", "amount", "300", "50", "120"):
        assert word in shown


def test_an_empty_list_says_every_tool_is_manual(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, {("GET", "/v1/auto"): {"tools": []}})
    assert main(["auto", "list"]) == 0
    assert "manual" in capsys.readouterr().out


ACT = {
    "id": "01ACT", "tool": "refund", "suggestion_id": "S1", "version": "sha256:bbbbbbbbbbbb",
    "previous": "sha256:aaaaaaaaaaaa", "diff": [], "evidence": {}, "gates": {}, "authority": {},
    "activated_at": "2026-12-12T10:00:00Z", "watch_until": "2026-12-12T12:00:00Z",
    "status": "rolled_back", "closed_at": "2026-12-12T10:30:00Z",
    "close_reason": "error rate 40% over 25 results, limit 20%", "outcome": {},
}  # fmt: skip


def test_activations_table_and_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _serve(monkeypatch, {("GET", "/v1/auto/activations"): {"activations": [ACT]}})
    assert main(["auto", "activations", "--tool", "refund", "--status", "rolled_back"]) == 0
    out = capsys.readouterr().out
    assert "01ACT" in out and "rolled_back" in out and "error rate 40%" in out
    assert seen[0].url.params["tool"] == "refund" and seen[0].url.params["status"] == "rolled_back"
    assert main(["auto", "activations", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["activations"][0]["id"] == "01ACT"


def test_run_prints_outcomes_and_dry_run_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answer = {
        "outcomes": [{"kind": "waiting", "tool": "refund", "detail": "would activate", "ref": "S1"}]
    }
    seen = _serve(monkeypatch, {("POST", "/v1/auto/run"): answer})
    assert main(["auto", "run", "--dry-run"]) == 0
    assert _sent(seen, "POST") == [{"dry_run": True}]
    out = capsys.readouterr().out
    assert "waiting" in out and "refund" in out and "would activate" in out
    assert main(["auto", "run"]) == 0
    assert _sent(seen, "POST")[-1] == {"dry_run": False}


def test_run_with_nothing_to_do(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, {("POST", "/v1/auto/run"): {"outcomes": []}})
    assert main(["auto", "run"]) == 0
    assert "nothing" in capsys.readouterr().out


def test_missing_token_exits_2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VETO_ADMIN_TOKEN")
    assert main(["auto", "list"]) == 2
