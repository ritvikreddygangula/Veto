import json

import pytest

from veto.cli import main

PRE_FIX = "testdata/fixtures/pre_gap_fix"


def _run(*extra: str) -> tuple[int, str, str]:
    return main(["test", "--policies", PRE_FIX, "--traces", "testdata/traces", *extra]), "", ""


def test_the_refund_fix_is_suggested_and_the_exit_code_still_says_mismatches(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, _, _ = _run("--suggest")
    out = capsys.readouterr().out
    assert code == 1
    assert "mismatches: 23" in out  # the normal report comes first, unchanged
    tail = out.split("suggestions:")[1]
    assert "issue_refund: expected block, got allow (9 calls)" in tail
    assert "refund-amount-cap (widen)" in tail
    assert "call.args.amount <= 0" in tail
    assert "fixes 9 of 9" in tail and "breaks nothing else" in tail
    assert "message was not changed" in tail
    assert "send_email: expected block, got allow (14 calls)" in tail and "fixes 8 of 14" in tail


def test_a_no_fix_group_shows_its_reason(capsys: pytest.CaptureFixture[str]) -> None:
    from veto.assist import cli as assist_cli
    from veto.assist.suggest import suggest
    from veto.policy import load_policies
    from veto.replay.traces import load_traces

    results = suggest(load_policies(PRE_FIX), load_traces("testdata/traces"), max_candidates=1)
    text = assist_cli.render_suggestions(results)
    assert "no fix: stopped after 1 candidates" in text


def test_nothing_to_fix_with_the_current_rules(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["test", "--policies", "policies", "--traces", "testdata/traces", "--suggest"])
    out = capsys.readouterr().out
    assert code == 0
    assert out.rstrip().endswith("nothing to fix")


def test_without_suggest_the_output_is_the_normal_report(
    capsys: pytest.CaptureFixture[str],
) -> None:
    main(["test", "--policies", PRE_FIX, "--traces", "testdata/traces"])
    out = capsys.readouterr().out
    assert "suggestions" not in out and out.rstrip().endswith("repeat-call-loop: 11")


def test_json_with_suggest_adds_a_suggestions_array(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        ["test", "--policies", PRE_FIX, "--traces", "testdata/traces", "--suggest", "--json"]
    )
    data = json.loads(capsys.readouterr().out)
    assert code == 1
    assert data["summary"]["mismatches"] == 23
    refund = next(s for s in data["suggestions"] if s["tool"] == "issue_refund")
    assert refund["policy_id"] == "refund-amount-cap" and refund["fixes"] == 9
    assert refund["group_size"] == 9 and refund["remaining_mismatches"] == 14
    assert "call.args.amount <= 0" in refund["after"]
