import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from veto.cli import main

TOKEN = "tok-123"
A, B = "sha256:aaaaaaaaaaaa", "sha256:bbbbbbbbbbbb"
VERSIONS = {
    "active": B,
    "versions": [
        {
            "version": B,
            "parent": A,
            "author": "dana",
            "created_at": "2026-12-13T10:05:00Z",
            "rules": 3,
        },
        {
            "version": A,
            "parent": None,
            "author": "seed",
            "created_at": "2026-12-13T10:00:00Z",
            "rules": 2,
        },
    ],
}


def _rules(*rules: tuple[str, str, bool]) -> str:
    out = "version: 1\npolicies:\n"
    for rid, effect, locked in rules:
        out += f"  - id: {rid}\n    tools: [t]\n    effect: {effect}\n"
        out += '    violation: "true"\n    message: m\n'
        out += "    locked: true\n" if locked else ""
    return out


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
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    monkeypatch.setattr("veto.approvals_cli._transport", httpx.MockTransport(handler))
    return seen


def test_list_marks_the_active_version(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _serve(monkeypatch, {("GET", "/v1/policies/versions"): VERSIONS})
    assert main(["policies", "list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith(f"* {B}") and "dana" in lines[0] and "3 rules" in lines[0]
    assert lines[1].startswith(f"  {A}") and "seed" in lines[1]
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"


def test_list_with_nothing_published(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, {("GET", "/v1/policies/versions"): {"active": None, "versions": []}})
    assert main(["policies", "list"]) == 0
    assert capsys.readouterr().out.strip() == "no versions"


def _content_routes() -> dict[tuple[str, str], Any]:
    old = _rules(("keep", "block", True), ("gone", "warn", False), ("moves", "block", False))
    new = _rules(("keep", "warn", True), ("moves", "block", False), ("fresh", "block", False))
    return {
        ("GET", "/v1/policies/versions"): VERSIONS,
        ("GET", f"/v1/policies/{A}"): {"version": A, "content": old},
        ("GET", f"/v1/policies/{B}"): {"version": B, "content": new},
    }


def test_diff_lists_changes_and_marks_locked_rules(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, _content_routes())
    assert main(["policies", "diff", A, B]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == [
        "removed  gone",
        "changed  keep (effect) [LOCKED]",
        "added    fresh",
    ]


def test_diff_defaults_the_second_version_to_the_active_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, _content_routes())
    assert main(["policies", "diff", A]) == 0
    assert "added    fresh" in capsys.readouterr().out


def test_diff_with_no_differences(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    routes = _content_routes()
    routes[("GET", f"/v1/policies/{B}")] = routes[("GET", f"/v1/policies/{A}")]
    _serve(monkeypatch, routes)
    assert main(["policies", "diff", A, B]) == 0
    assert capsys.readouterr().out.strip() == "no differences"


def test_diff_with_an_unknown_version_shows_the_servers_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, _content_routes())
    assert main(["policies", "diff", "sha256:nope", B]) == 1
    assert "no such version" in capsys.readouterr().err


def _file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "rules.yaml"
    path.write_text(text)
    return path


def test_publish_sends_the_canonical_yaml_and_defaults_the_parent(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    reply = {"version": "sha256:cccccccccccc", "rules": 1, "parent": B, "locked_changed": ["keep"]}
    seen = _serve(
        monkeypatch,
        {("GET", "/v1/policies/versions"): VERSIONS, ("POST", "/v1/policies"): reply},
    )
    path = _file(tmp_path, _rules(("keep", "block", True)))
    assert main(["policies", "publish", str(path), "--author", "dana"]) == 0
    out = capsys.readouterr().out
    assert f"publishing over {B}" in out and "published sha256:cccccccccccc" in out
    assert "locked rules changed: keep" in out
    post = next(r for r in seen if r.method == "POST")
    body = json.loads(post.content)
    assert (body["author"], body["parent"]) == ("dana", B)
    assert "id: keep" in body["policies"] and "locked: true" in body["policies"]


def test_an_explicit_parent_skips_the_lookup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    reply = {"version": "sha256:cccccccccccc", "rules": 1, "parent": A, "locked_changed": []}
    seen = _serve(monkeypatch, {("POST", "/v1/policies"): reply})
    path = _file(tmp_path, _rules(("keep", "block", False)))
    assert main(["policies", "publish", str(path), "--parent", A]) == 0
    assert [r.method for r in seen] == ["POST"]
    assert json.loads(seen[0].content)["parent"] == A


def test_publishing_a_directory_works(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    reply = {"version": "sha256:cccccccccccc", "rules": 2, "parent": A, "locked_changed": []}
    seen = _serve(monkeypatch, {("POST", "/v1/policies"): reply})
    (tmp_path / "a.yaml").write_text(_rules(("one", "block", False)))
    (tmp_path / "b.yaml").write_text(_rules(("two", "warn", False)))
    assert main(["policies", "publish", str(tmp_path), "--parent", A]) == 0
    text = json.loads(seen[0].content)["policies"]
    assert "id: one" in text and "id: two" in text


@pytest.mark.parametrize(
    "text",
    ["version: 1\npolicies: [", "version: 1\npolicies: []\n",
     "version: 1\npolicies:\n  - id: x\n    tools: [t]\n    effect: block\n"
     '    violation: "a >"\n    message: m\n'],
)  # fmt: skip
def test_a_local_error_exits_2_before_any_request(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    seen = _serve(monkeypatch, {})
    assert main(["policies", "publish", _file(tmp_path, text).as_posix(), "--parent", A]) == 2
    assert seen == [] and "veto policies" in capsys.readouterr().err


def test_a_stale_parent_prints_the_servers_message_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    err = {"error": {"code": "conflict", "message": "the active version is X, not Y"}}
    _serve(monkeypatch, {("POST", "/v1/policies"): httpx.Response(409, json=err)})
    path = _file(tmp_path, _rules(("keep", "block", False)))
    assert main(["policies", "publish", str(path), "--parent", A]) == 1
    assert "409" in capsys.readouterr().err


def test_rollback_posts_to_the_activate_route(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _serve(monkeypatch, {("POST", f"/v1/policies/{A}/activate"): {"version": A}})
    assert main(["policies", "rollback", A, "--actor", "eli"]) == 0
    assert json.loads(seen[0].content) == {"actor": "eli"}
    assert f"active is now {A}" in capsys.readouterr().out


def test_no_admin_token_exits_2_without_a_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("VETO_ADMIN_TOKEN")
    seen = _serve(monkeypatch, {})
    assert main(["policies", "list"]) == 2
    assert seen == [] and "VETO_ADMIN_TOKEN" in capsys.readouterr().err


def test_errors_are_prefixed_with_the_command_that_failed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, {})
    assert main(["policies", "rollback", "sha256:nope"]) == 1
    assert capsys.readouterr().err.startswith("veto policies: 404")
    assert main(["feedback", "list"]) == 1
    assert capsys.readouterr().err.startswith("veto feedback: 404")
