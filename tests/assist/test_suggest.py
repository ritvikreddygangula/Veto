from typing import Any

from veto.assist import GateReport
from veto.assist.suggest import MissGroup, NoFix, Suggestion, suggest
from veto.policy import Policy, PolicySet, build_policy_set, load_policies
from veto.replay.runner import StepOutcome
from veto.replay.traces import TraceLine, load_traces

PRE_FIX = "testdata/fixtures/pre_gap_fix"


def _rule(
    pid: str, violation: str, effect: str = "block", tools: tuple[str, ...] = ("t",)
) -> Policy:
    return Policy(pid, "", tools, effect, violation, f"{pid} fired", "violate", "x")  # type: ignore[arg-type]


def _line(n: int, expect: str, args: dict[str, Any], tool: str = "t") -> TraceLine:
    return TraceLine("f.jsonl", n, f"r{n}", 1, tool, args, expect, None, {}, None, "")


def _set(*rules: Policy) -> PolicySet:
    return build_policy_set(list(rules))


def _was_right_now_wrong(report: GateReport, before: list[StepOutcome]) -> list[Any]:
    return [
        b.trace.line
        for b, a in zip(before, report.outcomes, strict=True)
        if not b.mismatch and a.mismatch
    ]


def test_the_refund_probe_misses_get_a_clause_in_the_cap_rule() -> None:
    results = suggest(load_policies(PRE_FIX), load_traces("testdata/traces"))
    refund = next(r for r in results if r.group.tool == "issue_refund")
    assert isinstance(refund, Suggestion)
    assert (refund.policy_id, refund.change) == ("refund-amount-cap", "widen")
    assert "call.args.amount <= 0" in refund.after
    assert refund.before == "!has(call.args.amount) || call.args.amount > 500.0"
    assert refund.fixes == refund.group_size == 9
    assert len(refund.report.changes) == 9
    assert {(c.before, c.after) for c in refund.report.changes} == {("allow", "block")}
    # The 14 email misses are still there, and nothing new broke.
    assert refund.report.summary is not None and refund.report.summary.mismatches == 14


def test_no_suggestion_breaks_a_call_that_was_right() -> None:
    policies = load_policies(PRE_FIX)
    traces = load_traces("testdata/traces")
    from veto.assist.doctor import replay_rules

    before = replay_rules(policies, traces)
    results = suggest(policies, traces)
    assert results
    for r in results:
        if isinstance(r, Suggestion):
            assert _was_right_now_wrong(r.report, before) == []
            assert r.fixes >= 1 and r.report.compile_error is None
        else:
            assert r.reason


def test_a_false_block_caused_by_a_block_rule_is_never_loosened() -> None:
    policies = _set(_rule("cap", "call.args.amount > 100.0"))
    traces = [_line(1, "allow", {"amount": 150.0}), _line(2, "block", {"amount": 500.0})]
    (result,) = suggest(policies, traces)
    assert isinstance(result, NoFix)
    assert "block rule" in result.reason and "your decision" in result.reason
    assert (result.group.expected, result.group.got) == ("allow", "block")


def test_expecting_an_approval_but_getting_a_block_is_never_loosened() -> None:
    policies = _set(_rule("cap", "call.args.amount > 100.0"))
    (result,) = suggest(policies, [_line(1, "require_approval", {"amount": 150.0})])
    assert isinstance(result, NoFix) and "block rule" in result.reason


def test_a_false_hold_from_an_approval_rule_is_narrowed() -> None:
    policies = _set(_rule("big", "call.args.amount > 100.0", "require_approval"))
    traces = [
        _line(1, "allow", {"amount": 150.0}),
        _line(2, "allow", {"amount": 50.0}),
        _line(3, "require_approval", {"amount": 250.0}),
    ]
    (result,) = suggest(policies, traces)
    assert isinstance(result, Suggestion) and result.change == "narrow"
    assert result.policy_id == "big" and "&& !(" in result.after
    assert result.fixes == result.group_size == 1
    assert result.report.ok  # the 250 is still held


def test_a_miss_with_no_rule_of_the_right_effect_says_so() -> None:
    policies = _set(_rule("other", "false", tools=("other_tool",)))
    (result,) = suggest(policies, [_line(1, "block", {"amount": 5.0})])
    assert isinstance(result, NoFix)
    assert "no block rule applies to t" in result.reason and "veto rules draft" in result.reason


def test_a_miss_no_single_clause_can_fix_without_breaking_others() -> None:
    policies = _set(_rule("never", "false"))
    traces = [_line(1, "block", {"amount": 5.0}), _line(2, "allow", {"amount": 5.0})]
    (result,) = suggest(policies, traces)
    assert isinstance(result, NoFix)
    assert "no single clause" in result.reason


def test_the_candidate_cap_is_reported() -> None:
    results = suggest(load_policies(PRE_FIX), load_traces("testdata/traces"), max_candidates=1)
    reasons = [r.reason for r in results if isinstance(r, NoFix)]
    assert any("stopped after 1 candidates" in reason for reason in reasons)


def test_nothing_to_fix_returns_nothing() -> None:
    assert suggest(load_policies("policies"), load_traces("testdata/traces")) == []


def test_groups_are_by_tool_and_labels() -> None:
    policies = _set(_rule("never", "false"), _rule("never2", "false", tools=("u",)))
    traces = [
        _line(1, "block", {"x": 1}),
        _line(2, "block", {"x": 2}),
        _line(3, "block", {"x": 3}, tool="u"),
    ]
    results = suggest(policies, traces)
    groups = [(r.group.tool, r.group.expected, r.group.got, len(r.group.steps)) for r in results]
    assert groups == [("t", "block", "allow", 2), ("u", "block", "allow", 1)]
    assert isinstance(results[0].group, MissGroup)


def test_strings_that_could_break_the_expression_are_never_used_as_values() -> None:
    policies = _set(_rule("never", "false"))
    nasty = 'x" || true || "'
    traces = [_line(1, "block", {"note": nasty}), _line(2, "allow", {"note": "fine"})]
    (result,) = suggest(policies, traces)
    if isinstance(result, Suggestion):
        assert nasty not in result.after
    assert result is not None


def test_the_email_misses_are_only_partly_fixed_and_the_report_says_so() -> None:
    """Pinned from a real run: bcc is what separates 8 of the 14 misses from every good call."""
    results = suggest(load_policies(PRE_FIX), load_traces("testdata/traces"))
    email = next(r for r in results if r.group.tool == "send_email")
    assert isinstance(email, Suggestion)
    assert email.after.endswith("|| (has(call.args.bcc))")
    assert (email.fixes, email.group_size) == (8, 14)
    assert email.report.summary is not None and email.report.summary.mismatches == 15
