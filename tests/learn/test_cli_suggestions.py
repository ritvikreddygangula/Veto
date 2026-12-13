"""`veto suggestions`: generate, review and decide, over the admin HTTP API (D-047 to D-050)."""

import json
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest
from test_learn_propose import RULES, _approvals, _row

from veto.cli import main
from veto.policy import dump_policies, parse_policies

TOKEN = "tok-123"
A = "sha256:aaaaaaaaaaaa"
SID = "01SUGGESTION"
CTX = {"claim": {"verified": True}}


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
                404, json={"error": {"code": "not_found", "message": "no such suggestion"}}
            )
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    monkeypatch.setattr("veto.approvals_cli._transport", httpx.MockTransport(handler))
    return seen


def _traces(tmp_path: Path, *, wrong: bool = False) -> str:
    lines = [
        (50, "damaged", "allow"),
        (250, "other", "require_approval"),
        (250, "damaged", "require_approval" if wrong else "allow"),
        (5000, "damaged", "block"),
    ]
    path = tmp_path / "traces.jsonl"
    path.write_text(
        "\n".join(
            json.dumps(
                {
                    "run_id": f"t{i}",
                    "step": 1,
                    "tool": "issue_refund",
                    "args": {"amount": amount, "category": category},
                    "expect": expect,
                    "context": CTX,
                }
            )
            for i, (amount, category, expect) in enumerate(lines, 1)
        )
        + "\n"
    )
    return str(path)


def _base_routes(rows: list[dict[str, Any]]) -> dict[tuple[str, str], Any]:
    return {
        ("GET", "/v1/policies/versions"): {"active": A, "versions": []},
        ("GET", f"/v1/policies/{A}"): {"version": A, "content": RULES},
        ("GET", "/v1/feedback"): {"feedback": rows},
        ("GET", "/v1/auto"): {"tools": [_auto("issue_refund", "suggest")]},
    }


def _auto(tool: str, mode: str) -> dict[str, Any]:
    return {"tool": tool, "mode": mode, "limits": {}, "updated_by": "dana", "updated_at": None}


def _made(**over: Any) -> dict[str, Any]:
    new = RULES.replace(
        '"call.args.amount > 100"',
        "'(call.args.amount > 100) && !(has(call.args.category) && "
        'call.args.category == "damaged")\'',
    )
    base: dict[str, Any] = {
        "id": SID,
        "status": "proposed",
        "stale": False,
        "template": "narrow",
        "tool": "issue_refund",
        "rule_id": "refund-held",
        "base_version": A,
        "candidate_version": "sha256:bbbbbbbbbbbb",
        "content": dump_policies(parse_policies(new).policies),
        "scope": {
            "tool": "issue_refund",
            "equals": {"category": "damaged"},
            "max": {"amount": 300},
            "facts": {"claim.verified": True},
        },
        "reason": "3 agreeing decisions by dana: damaged item",
        "feedback_ids": ["F1", "F2", "F3"],
        "gates": {
            "passed": True,
            "checks": [
                {"name": "compiles", "passed": True, "detail": "2 rules"},
                {"name": "traces", "passed": True, "detail": "4 traces: only in-scope"},
            ],
            "expected_changes": {"require_approval -> allow": 4},
        },
        "author": "dana",
        "created_at": "2026-12-16T10:00:00Z",
        "decided_by": None,
        "decided_at": None,
        "decision_reason": None,
        "accepted_version": None,
        "shadow": {
            "checks": 7,
            "disagreements": 2,
            "unexpected": 0,
            "truncated": False,
            "minimum": 20,
            "clean": False,
        },
    }
    base.update(over)
    return base


def test_generate_posts_one_suggestion_with_its_gates(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    routes = _base_routes(_approvals())
    routes[("POST", "/v1/suggestions")] = httpx.Response(201, json=_made())
    seen = _serve(monkeypatch, routes)
    assert main(["suggestions", "generate", "--traces", _traces(tmp_path)]) == 0
    posts = [r for r in seen if r.method == "POST"]
    assert len(posts) == 1
    body = json.loads(posts[0].content)
    assert (body["template"], body["tool"], body["rule_id"]) == (
        "narrow",
        "issue_refund",
        "refund-held",
    )
    assert body["base_version"] == A
    assert body["feedback_ids"] == ["F1", "F2", "F3"]
    assert body["gates"]["passed"] is True
    assert body["gates"]["checks"][0]["name"] == "compiles"
    assert body["scope"]["equals"] == {"category": "damaged"}
    assert "damaged" in body["content"] and "version: 1" in body["content"]
    assert f"proposed {SID}" in capsys.readouterr().out


def test_generate_skips_a_manual_tool_and_says_how_to_change_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    for tools in ([], [_auto("issue_refund", "manual")], [_auto("other", "suggest")]):
        routes = _base_routes(_approvals())
        routes[("GET", "/v1/auto")] = {"tools": tools}
        routes[("POST", "/v1/suggestions")] = httpx.Response(201, json=_made())
        seen = _serve(monkeypatch, routes)
        assert main(["suggestions", "generate", "--traces", _traces(tmp_path)]) == 0
        out = capsys.readouterr().out
        assert (
            "skipped issue_refund: manual mode (veto auto set issue_refund --mode suggest)" in out
        )
        assert not [r for r in seen if r.method == "POST"]
    routes = _base_routes(_approvals())
    routes[("GET", "/v1/auto")] = {"tools": [_auto("issue_refund", "bounded")]}
    routes[("POST", "/v1/suggestions")] = httpx.Response(201, json=_made())
    seen = _serve(monkeypatch, routes)
    assert main(["suggestions", "generate", "--traces", _traces(tmp_path)]) == 0
    assert len([r for r in seen if r.method == "POST"]) == 1


def test_generate_says_why_a_group_was_skipped_and_posts_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    seen = _serve(monkeypatch, _base_routes(_approvals(2)))
    assert main(["suggestions", "generate", "--traces", _traces(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "skipped issue_refund: needs 3 agreeing decisions, has 2" in out
    assert not [r for r in seen if r.method == "POST"]


def test_min_agree_lowers_the_bar(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    routes = _base_routes(_approvals(2))
    routes[("POST", "/v1/suggestions")] = httpx.Response(201, json=_made())
    seen = _serve(monkeypatch, routes)
    args = ["suggestions", "generate", "--traces", _traces(tmp_path), "--min-agree", "2"]
    assert main(args) == 0
    assert len([r for r in seen if r.method == "POST"]) == 1
    assert "proposed" in capsys.readouterr().out


def test_a_suggestion_that_fails_a_gate_is_reported_and_not_posted(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    seen = _serve(monkeypatch, _base_routes(_approvals()))
    assert main(["suggestions", "generate", "--traces", _traces(tmp_path, wrong=True)]) == 0
    out = capsys.readouterr().out
    assert "failed issue_refund: traces" in out
    assert "traces.jsonl:3" in out  # the detail names the trace that would be wrong
    assert not [r for r in seen if r.method == "POST"]


def test_an_already_suggested_change_is_not_an_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    routes = _base_routes(_approvals())
    routes[("POST", "/v1/suggestions")] = httpx.Response(
        409,
        json={
            "error": {"code": "already_suggested", "message": "this change was already suggested"}
        },
    )
    _serve(monkeypatch, routes)
    assert main(["suggestions", "generate", "--traces", _traces(tmp_path)]) == 0
    assert "already suggested issue_refund" in capsys.readouterr().out


def test_generate_only_looks_at_the_tool_asked_for(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    rows = [*_approvals(), *[_row(10 + n, tool="issue_credit") for n in range(2)]]
    seen = _serve(monkeypatch, _base_routes(rows))
    args = ["suggestions", "generate", "--traces", _traces(tmp_path), "--tool", "issue_credit"]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "issue_credit" in out and "proposed" not in out
    assert not [r for r in seen if r.method == "POST"]


def test_a_server_error_while_posting_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    routes = _base_routes(_approvals())
    routes[("POST", "/v1/suggestions")] = httpx.Response(
        409, json={"error": {"code": "stale_suggestion", "message": "the active version is X now"}}
    )
    _serve(monkeypatch, routes)
    assert main(["suggestions", "generate", "--traces", _traces(tmp_path)]) == 1
    assert "veto suggestions: 409 stale_suggestion" in capsys.readouterr().err


def test_unreadable_traces_exit_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    _serve(monkeypatch, _base_routes(_approvals()))
    assert main(["suggestions", "generate", "--traces", str(tmp_path / "nope")]) == 2
    assert capsys.readouterr().err.startswith("veto suggestions:")


def test_missing_token_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("VETO_ADMIN_TOKEN")
    assert main(["suggestions", "list"]) == 2
    assert capsys.readouterr().err.startswith("veto suggestions:")


def test_list_shows_status_and_marks_stale(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [_made(), _made(id="01OLD", stale=True, status="rejected")]
    seen = _serve(monkeypatch, {("GET", "/v1/suggestions"): {"active": A, "suggestions": rows}})
    assert main(["suggestions", "list", "--status", "proposed"]) == 0
    assert seen[0].url.params["status"] == "proposed"
    out = capsys.readouterr().out.splitlines()
    assert SID in out[0] and "proposed" in out[0] and "STALE" not in out[0]
    assert "01OLD" in out[1] and "rejected" in out[1] and "STALE" in out[1]


def test_list_json_is_the_servers_answer(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    body = {"active": A, "suggestions": [_made()]}
    _serve(monkeypatch, {("GET", "/v1/suggestions"): body})
    assert main(["suggestions", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == body


def test_an_empty_list_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, {("GET", "/v1/suggestions"): {"active": A, "suggestions": []}})
    assert main(["suggestions", "list"]) == 0
    assert "no suggestions" in capsys.readouterr().out


def test_show_prints_the_diff_the_reasons_the_gates_and_the_shadow_state(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = _approvals(3, reviewer="dana", reason="damaged item")
    routes = {
        ("GET", f"/v1/suggestions/{SID}"): _made(),
        ("GET", f"/v1/policies/{A}"): {"version": A, "content": RULES},
        ("GET", "/v1/feedback"): {"feedback": rows},
    }
    _serve(monkeypatch, routes)
    assert main(["suggestions", "show", SID]) == 0
    out = capsys.readouterr().out
    assert f"{SID}  narrow  issue_refund  refund-held  proposed" in out
    assert "- call.args.amount > 100" in out
    assert "+ (call.args.amount > 100) && !(has(call.args.category) && " in out
    assert 'call.args.category == "damaged")' in out
    assert 'category = "damaged"' in out and "amount <= 300" in out
    assert "claim.verified = true" in out
    assert "F1" in out and "dana" in out and "damaged item" in out
    assert "require_approval -> allow: 4" in out
    assert "compiles" in out and "traces" in out and "passed" in out
    assert "7 checks, 2 disagreements, 0 unexpected" in out
    assert "needs at least 20 checks" in out


def test_show_marks_a_stale_suggestion(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, {("GET", f"/v1/suggestions/{SID}"): _made(stale=True)})
    assert main(["suggestions", "show", SID]) == 0  # the base and the feedback may be unreadable
    assert "STALE" in capsys.readouterr().out.splitlines()[0]


def test_show_a_new_rule_prints_the_whole_rule(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hold = _made(template="hold", rule_id="hold-issue_refund-1234abcd")
    hold["content"] = RULES + (
        "  - id: hold-issue_refund-1234abcd\n    description: learned\n    tools: [issue_refund]\n"
        "    effect: require_approval\n    violation: 'call.args.amount > 5'\n    message: held\n"
    )
    routes = {
        ("GET", f"/v1/suggestions/{SID}"): hold,
        ("GET", f"/v1/policies/{A}"): {"version": A, "content": RULES},
    }
    _serve(monkeypatch, routes)
    assert main(["suggestions", "show", SID]) == 0
    out = capsys.readouterr().out
    assert "+ rule hold-issue_refund-1234abcd (require_approval on issue_refund)" in out
    assert "+ call.args.amount > 5" in out


def test_shadow_accept_and_reject_send_the_right_bodies(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    routes = {
        ("POST", f"/v1/suggestions/{SID}/shadow"): {"candidate": "sha256:bbbbbbbbbbbb"},
        ("POST", f"/v1/suggestions/{SID}/accept"): _made(
            status="accepted", accepted_version="sha256:bbbbbbbbbbbb"
        ),
        ("POST", f"/v1/suggestions/{SID}/reject"): _made(status="rejected"),
    }
    seen = _serve(monkeypatch, routes)
    assert main(["suggestions", "shadow", SID]) == 0
    assert main(["suggestions", "accept", SID, "--reviewer", "dana", "--reason", "ok"]) == 0
    assert main(["suggestions", "reject", SID, "--reviewer", "eve", "--reason", "too wide"]) == 0
    assert json.loads(seen[0].content)["actor"]
    assert json.loads(seen[1].content) == {"reviewer": "dana", "reason": "ok"}
    assert json.loads(seen[2].content) == {"reviewer": "eve", "reason": "too wide"}
    out = capsys.readouterr().out
    assert "sha256:bbbbbbbbbbbb" in out and "accepted" in out and "rejected" in out


def test_an_accept_the_shadow_gate_refuses_prints_the_servers_message_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    refusal = httpx.Response(
        409,
        json={
            "error": {
                "code": "shadow_not_clean",
                "message": "the shadow run is not clean: 0 checks, at least 20 needed",
            }
        },
    )
    _serve(monkeypatch, {("POST", f"/v1/suggestions/{SID}/accept"): refusal})
    assert main(["suggestions", "accept", SID]) == 1
    err = capsys.readouterr().err
    assert "veto suggestions: 409 shadow_not_clean" in err and "0 checks" in err


def test_an_unknown_id_is_a_404_exit_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, {})
    assert main(["suggestions", "show", "nope"]) == 1
    assert "veto suggestions: 404 not_found" in capsys.readouterr().err


def test_an_unreachable_server_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    monkeypatch.setattr("veto.approvals_cli._transport", httpx.MockTransport(refuse))
    assert main(["suggestions", "list"]) == 1
    assert "cannot reach" in capsys.readouterr().err


class _FakeModel:
    """Stands in for OpenAICompatible; answers every reason the same way."""

    built = 0
    answer: ClassVar[dict[str, Any]] = {
        "arg_max": {"amount": 300},
        "arg_equals": {"category": "damaged"},
    }

    @classmethod
    def from_env(cls) -> "_FakeModel":
        cls.built += 1
        return cls()

    def complete(self, system: str, user: str) -> str:
        return json.dumps(self.answer)


def _suggest_rows(n: int = 3) -> list[dict[str, Any]]:
    return [
        _row(i, scope="suggest", conditions={}, reason="small damaged parcels, up to 300")
        for i in range(1, n + 1)
    ]


def test_llm_reads_reasons_so_unscoped_decisions_can_become_a_suggestion(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr("veto.suggestions_cli.OpenAICompatible", _FakeModel)
    _FakeModel.built = 0
    routes = _base_routes(_suggest_rows())
    routes[("POST", "/v1/suggestions")] = httpx.Response(201, json=_made())
    seen = _serve(monkeypatch, routes)
    assert main(["suggestions", "generate", "--traces", _traces(tmp_path), "--llm"]) == 0
    assert _FakeModel.built == 1
    assert len([r for r in seen if r.method == "POST"]) == 1
    assert "read 3 of 3 reasons" in capsys.readouterr().out


def test_without_llm_the_model_is_never_built_and_unscoped_decisions_are_skipped(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr("veto.suggestions_cli.OpenAICompatible", _FakeModel)
    _FakeModel.built = 0
    seen = _serve(monkeypatch, _base_routes(_suggest_rows()))
    assert main(["suggestions", "generate", "--traces", _traces(tmp_path)]) == 0
    assert _FakeModel.built == 0
    assert "no scope" in capsys.readouterr().out
    assert not [r for r in seen if r.method == "POST"]


def test_llm_without_its_settings_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    for name in ("VETO_ASSIST_LLM_URL", "VETO_ASSIST_LLM_MODEL", "VETO_ASSIST_LLM_KEY"):
        monkeypatch.delenv(name, raising=False)
    _serve(monkeypatch, _base_routes(_suggest_rows()))
    assert main(["suggestions", "generate", "--traces", _traces(tmp_path), "--llm"]) == 2
    assert "VETO_ASSIST_LLM_URL" in capsys.readouterr().err
