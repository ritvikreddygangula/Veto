"""The three "done when" lines of the rule assistant, pinned in one place."""

import json
from pathlib import Path

import pytest

from veto.assist.draft import draft
from veto.cli import main
from veto.policy import load_policies
from veto.replay.traces import load_traces

TRACES = "testdata/traces"


def test_doctor_finds_the_planted_dead_rule_and_the_planted_erroring_rule(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(
        [
            "rules",
            "doctor",
            "--policies",
            "testdata/fixtures/doctor/planted.yaml",
            "--json",
            "--traces",
            TRACES,
        ]
    )
    found = {(f["kind"], f["policy_id"]) for f in json.loads(capsys.readouterr().out)["findings"]}
    assert code == 1
    assert ("never_matched", "refund-over-9000") in found
    assert ("errors", "email-subject-length") in found


def test_test_suggest_finds_the_refund_cap_fix_for_non_positive_refunds(
    capsys: pytest.CaptureFixture[str],
) -> None:
    main(
        [
            "test",
            "--policies",
            "testdata/fixtures/pre_gap_fix",
            "--traces",
            TRACES,
            "--suggest",
            "--json",
        ]
    )
    suggestions = json.loads(capsys.readouterr().out)["suggestions"]
    refund = next(s for s in suggestions if s["tool"] == "issue_refund")
    assert refund["policy_id"] == "refund-amount-cap"
    assert refund["after"].endswith("|| (has(call.args.amount) && call.args.amount <= 0)")
    assert refund["fixes"] == refund["group_size"] == 9


def test_draft_from_the_sentence_decides_like_the_starter_email_rule_and_passes_its_cases() -> None:
    starter = load_policies("policies")
    traces = load_traces(TRACES)
    result = draft("only email addresses at our domain", {"domain": "example.com"}, starter, traces)
    assert result.own_cases.ok
    assert result.ok and not result.existing.changes  # no decision in 488 steps differs
    # on the generated cases the starter's rule gives the same decisions as the new one
    from veto.assist.gate import gate
    from veto.policy import build_policy_set

    starter_email = [p for p in starter.policies if p.id == "email-recipient-allowlist"]
    theirs = gate(build_policy_set(starter_email), result.cases)
    decided = {o.trace.run_id: o.decision for o in theirs.outcomes}  # replay order is by run id
    assert decided == {c.run_id: c.expect for c in result.cases}


def test_the_starter_still_replays_with_no_mismatches() -> None:
    assert main(["test", "--policies", "policies", "--traces", TRACES]) == 0
    assert Path("policies/starter.yaml").exists()
