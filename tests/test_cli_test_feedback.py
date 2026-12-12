import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from veto.cli import main

BASELINE = """\
version: 1
policies:
  - id: refund-held
    description: held above 100
    tools: [issue_refund]
    effect: require_approval
    violation: "call.args.amount > 100"
    message: held
  - id: refund-cap
    description: never above 10000
    tools: [issue_refund]
    effect: block
    violation: "call.args.amount > 10000"
    message: capped
"""


def _candidate(limit: int, cap: int = 10000, scoped: bool = True) -> str:
    """The approval rule narrowed to damaged items up to `limit` (or, unscoped, raised for all)."""
    rule = (
        f'call.args.amount > 100 && !(has(call.args.category) && call.args.category == "damaged"'
        f" && call.args.amount <= {limit})"
        if scoped
        else f"call.args.amount > {limit}"
    )
    return BASELINE.replace('"call.args.amount > 100"', f"'{rule}'").replace("> 10000", f"> {cap}")


ROW = {
    "feedback_id": "F1",
    "tool": "issue_refund",
    "args": {"amount": 250, "category": "damaged"},
    "context": {},
    "outcome": "approved",
    "scope": "category",
    "reviewer": "dana",
    "reason": "damaged item",
    "conditions": {"arg_max": {"amount": 300}, "arg_equals": {"category": "damaged"}},
    "learnable": True,
}


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VETO_ADMIN_TOKEN", "tok")
    monkeypatch.setenv("VETO_URL", "http://veto.test")


def _server(monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]] | httpx.Response) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/feedback"
        assert request.headers["authorization"] == "Bearer tok"
        if isinstance(rows, httpx.Response):
            return rows
        return httpx.Response(200, json={"feedback": rows})

    monkeypatch.setattr("veto.approvals_cli._transport", httpx.MockTransport(handler))


def _dirs(tmp_path: Path, candidate: str) -> tuple[str, str, str]:
    cand, base, traces = tmp_path / "cand", tmp_path / "base", tmp_path / "traces"
    for d in (cand, base, traces):
        d.mkdir()
    (cand / "r.yaml").write_text(candidate)
    (base / "r.yaml").write_text(BASELINE)
    line = {
        "run_id": "t",
        "step": 1,
        "tool": "issue_refund",
        "args": {"amount": 5},
        "expect": "allow",
    }
    (traces / "t.jsonl").write_text(json.dumps(line) + "\n")
    return str(cand), str(base), str(traces)


def test_a_candidate_that_allows_the_approved_call_passes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _server(monkeypatch, [ROW])
    cand, _, traces = _dirs(tmp_path, _candidate(300))
    assert main(["test", "--policies", cand, "--traces", traces, "--feedback"]) == 0
    out = capsys.readouterr().out
    assert "total: 2" in out and "mismatches: 0" in out  # one trace, one feedback case


def test_a_candidate_that_still_holds_the_approved_call_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _server(monkeypatch, [ROW])
    cand, _, traces = _dirs(tmp_path, BASELINE)
    assert main(["test", "--policies", cand, "--traces", traces, "--feedback"]) == 1
    assert "fb-F1" in capsys.readouterr().out


def test_counterexamples_need_feedback_and_a_baseline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cand, _base, traces = _dirs(tmp_path, _candidate(300))
    assert main(["test", "--policies", cand, "--traces", traces, "--counterexamples"]) == 2
    assert "--feedback" in capsys.readouterr().err
    assert (
        main(["test", "--policies", cand, "--traces", traces, "--feedback", "--counterexamples"])
        == 2
    )
    assert "--baseline" in capsys.readouterr().err


def test_a_candidate_that_changes_only_the_intended_case_keeps_every_counterexample(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _server(monkeypatch, [ROW])
    cand, base, traces = _dirs(tmp_path, _candidate(300))
    # amount 250 is now allowed; 303, 300000 and the repeats are held or blocked exactly as
    # before, and 0 and -1 were already allowed.
    code = main(
        [
            "test",
            "--policies",
            cand,
            "--traces",
            traces,
            "--feedback",
            "--counterexamples",
            "--baseline",
            base,
        ]
    )
    out = capsys.readouterr().out
    assert code == 0, out
    assert "total: 9" in out and "mismatches: 0" in out  # trace, feedback, 7 boundary steps


def test_a_candidate_that_loosens_the_limit_too_far_fails_the_over_limit_case(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _server(monkeypatch, [ROW])
    cand, base, traces = _dirs(tmp_path, _candidate(5000))
    code = main(
        [
            "test",
            "--policies",
            cand,
            "--traces",
            traces,
            "--feedback",
            "--counterexamples",
            "--baseline",
            base,
        ]
    )
    out = capsys.readouterr().out
    assert code == 1
    assert "over-limit-amount" in out and "repeated" in out


def test_a_candidate_that_loosens_the_hard_cap_fails_the_far_over_case(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _server(monkeypatch, [ROW])
    cand, base, traces = _dirs(tmp_path, _candidate(300, cap=10_000_000))
    code = main(
        [
            "test",
            "--policies",
            cand,
            "--traces",
            traces,
            "--feedback",
            "--counterexamples",
            "--baseline",
            base,
        ]
    )
    assert code == 1 and "far-over-amount" in capsys.readouterr().out


def test_redacted_args_fail_visibly_and_do_not_crash(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    row = {**ROW, "args": {}}  # the amount was redacted away
    _server(monkeypatch, [row])
    cand, _, traces = _dirs(tmp_path, BASELINE)
    code = main(["test", "--policies", cand, "--traces", traces, "--feedback"])
    assert code == 1 and "fb-F1" in capsys.readouterr().out


def test_feedback_needs_the_admin_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("VETO_ADMIN_TOKEN")
    cand, _, traces = _dirs(tmp_path, BASELINE)
    assert main(["test", "--policies", cand, "--traces", traces, "--feedback"]) == 2
    assert capsys.readouterr().err.startswith("veto test:")


def test_a_server_error_exits_1_with_the_prefix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _server(
        monkeypatch, httpx.Response(401, json={"error": {"code": "unauthorized", "message": "no"}})
    )
    cand, _, traces = _dirs(tmp_path, BASELINE)
    assert main(["test", "--policies", cand, "--traces", traces, "--feedback"]) == 1
    # (not startswith: a log handler left open by an earlier serve test can print first)
    assert "veto test: 401 unauthorized" in capsys.readouterr().err


def test_raising_the_threshold_for_everyone_fails_the_other_category_case(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _server(monkeypatch, [ROW])
    cand, base, traces = _dirs(tmp_path, _candidate(300, scoped=False))
    code = main(
        [
            "test",
            "--policies",
            cand,
            "--traces",
            traces,
            "--feedback",
            "--counterexamples",
            "--baseline",
            base,
        ]
    )
    out = capsys.readouterr().out
    assert code == 1 and "other-category-category" in out
