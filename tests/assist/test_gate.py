from typing import Any

import pytest

from veto.assist import gate
from veto.policy import Policy, build_policy_set, load_policies
from veto.replay.traces import TraceLine, load_traces


def _policy(
    pid: str, violation: str, effect: str = "block", tools: tuple[str, ...] = ("t",)
) -> Policy:
    return Policy(pid, "", tools, effect, violation, f"{pid} fired", "violate", "x")  # type: ignore[arg-type]


def _line(step: int, expect: str, amount: float = 1.0, run: str = "r1") -> TraceLine:
    args: dict[str, Any] = {"amount": amount}
    return TraceLine("f.jsonl", step, run, step, "t", args, expect, None, {}, None, "")


BASE = build_policy_set([_policy("cap", "call.args.amount > 100.0")])
TRACES = [_line(1, "allow", 5.0), _line(2, "block", 500.0)]


def test_a_clean_candidate_is_ok_with_no_changes() -> None:
    report = gate(BASE, TRACES, BASE)
    assert report.ok and report.compile_error is None
    assert report.changes == []
    assert report.summary is not None and report.summary.total == 2


def test_a_bad_expression_reports_the_compile_error_and_does_not_raise() -> None:
    broken = build_policy_set([_policy("cap", "call.args.amount >")])
    report = gate(broken, TRACES)
    assert not report.ok
    assert report.compile_error is not None and "cap" in report.compile_error
    assert report.outcomes == [] and report.summary is None and report.changes == []


def test_a_changed_decision_is_listed_with_its_reason() -> None:
    looser = build_policy_set([_policy("cap", "call.args.amount > 1000.0")])
    report = gate(looser, TRACES, BASE)
    assert not report.ok  # step 2 is labeled block
    (change,) = report.changes
    assert (change.run_id, change.step, change.tool) == ("r1", 2, "t")
    assert (change.before, change.after) == ("block", "allow")
    assert change.policies_before == ("cap",) and change.policies_after == ()
    assert (change.file, change.line) == ("f.jsonl", 2)


def test_precomputed_baseline_outcomes_give_the_same_changes() -> None:
    looser = build_policy_set([_policy("cap", "call.args.amount > 1000.0")])
    first = gate(looser, TRACES, BASE)
    base_outcomes = gate(BASE, TRACES).outcomes
    second = gate(looser, TRACES, baseline_outcomes=base_outcomes)
    assert second.changes == first.changes


def test_without_a_baseline_there_are_no_changes() -> None:
    assert gate(build_policy_set([_policy("cap", "false")]), TRACES).changes == []


def test_the_starter_policies_pass_on_the_repo_traces() -> None:
    traces = load_traces("testdata/traces")
    starter = load_policies("policies")
    report = gate(starter, traces, starter)
    assert report.ok and report.summary is not None
    assert report.summary.total == len(traces) == 488


def test_empty_traces_are_an_error_not_a_pass() -> None:
    with pytest.raises(ValueError, match="no traces"):
        gate(BASE, [])


def test_changes_are_in_trace_order() -> None:
    looser = build_policy_set([_policy("cap", "false")])
    traces = [_line(1, "block", 500.0), _line(2, "block", 600.0, run="r0")]
    report = gate(looser, traces, BASE)
    assert [(c.run_id, c.step) for c in report.changes] == [("r0", 2), ("r1", 1)]
