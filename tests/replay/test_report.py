"""Text and JSON rendering of replay results."""

import json

from veto.engine import Violation
from veto.replay.metrics import summarize
from veto.replay.report import render_json, render_text
from veto.replay.runner import StepOutcome
from veto.replay.traces import TraceLine


def out(
    expect: str,
    got: str,
    *policies: str,
    expect_policies: tuple[str, ...] | None = None,
    line: int = 1,
    run_id: str = "r1",
    step: int = 1,
    tool: str = "issue_refund",
) -> StepOutcome:
    trace = TraceLine(
        "t.jsonl", line, run_id, step, tool, {}, expect, expect_policies, {}, None, ""
    )
    violations = [Violation(p, "block", "m", False) for p in policies]
    fired = {v.policy_id for v in violations}
    missing = tuple(p for p in expect_policies or () if p not in fired)
    return StepOutcome(trace, got, violations, missing)


def test_text_report_lists_mismatch_line() -> None:
    outcomes = [
        out("allow", "block", "refund-amount-cap", "refund-requires-order-lookup", line=3, step=2),
        out("block", "block", "refund-amount-cap", expect_policies=("x",), line=4, step=3),
        out("allow", "allow", line=5),
    ]
    text = render_text(outcomes, summarize(outcomes))
    lines = text.splitlines()
    assert lines[0] == (
        "MISMATCH t.jsonl:3 run=r1 step=2 tool=issue_refund expected=allow got=block "
        "policies=refund-amount-cap,refund-requires-order-lookup missing=-"
    )
    assert lines[1] == (
        "MISMATCH t.jsonl:4 run=r1 step=3 tool=issue_refund expected=block got=block "
        "policies=refund-amount-cap missing=x"
    )
    assert not any(line.startswith("MISMATCH") for line in lines[2:])


def test_text_report_no_policies_prints_dash() -> None:
    outcomes = [out("block", "allow")]
    assert "policies=- missing=-" in render_text(outcomes, summarize(outcomes))


def test_text_report_summary_block() -> None:
    outcomes = [
        out("block", "block", "a"),
        out("allow", "block", "a", "b"),
        out("block", "allow"),
        out("allow", "allow"),
    ]
    text = render_text(outcomes, summarize(outcomes))
    assert "total: 4" in text
    assert "mismatches: 2" in text
    assert "precision: 0.500" in text
    assert "recall: 0.500" in text
    assert "false_block_rate: 0.500" in text
    assert "exact_accuracy: 0.500" in text
    assert "  a: 2" in text and "  b: 1" in text
    header = next(line for line in text.splitlines() if "require_approval" in line)
    assert header.split()[-3:] == ["allow", "block", "require_approval"]
    rows = {ln.split()[0]: ln.split()[1:] for ln in text.splitlines() if ln.startswith("  ")}
    assert rows["allow"] == ["1", "1", "0"]
    assert rows["block"] == ["1", "1", "0"]


def test_text_report_prints_null() -> None:
    outcomes = [out("allow", "allow")]
    text = render_text(outcomes, summarize(outcomes))
    assert "precision: null" in text
    assert "recall: null" in text
    assert "nan" not in text.lower()


def test_json_report_round_trips() -> None:
    outcomes = [out("allow", "block", "a", line=7, step=2), out("allow", "allow")]
    data = json.loads(render_json(outcomes, summarize(outcomes)))
    assert set(data) == {"summary", "mismatches"}
    assert data["summary"]["total"] == 2
    assert data["summary"]["precision"] == 0.0
    assert data["summary"]["recall"] is None
    assert data["summary"]["false_block_rate"] == 0.5
    assert data["mismatches"] == [
        {
            "file": "t.jsonl",
            "line": 7,
            "run_id": "r1",
            "step": 2,
            "tool": "issue_refund",
            "expected": "allow",
            "got": "block",
            "policies": ["a"],
            "missing": [],
        }
    ]


def test_json_null_is_literal_null() -> None:
    outcomes = [out("allow", "allow")]
    raw = render_json(outcomes, summarize(outcomes))
    assert '"precision": null' in raw
    assert "NaN" not in raw
