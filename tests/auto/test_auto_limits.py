"""Limits an admin writes for a tool, and the checks that keep automation inside them (D-051/52)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from veto.auto.limits import AutoLimits, evidence_problems, scope_problems
from veto.learn.scope import Scope
from veto.state.base import ShadowReport, Suggestion

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)

LIMITS = AutoLimits.parse(
    {"equals": {"category": ["damaged", "defective"]}, "ceilings": {"amount": 300}}
)


def _sug(
    equals: dict[str, Any] | None = None, maximum: dict[str, float] | None = None, **kw: Any
) -> Suggestion:
    scope = Scope(
        "refund",
        {"category": "damaged"} if equals is None else equals,
        {"amount": 250.0} if maximum is None else maximum,
    )
    base: dict[str, Any] = {
        "id": "s1", "status": "proposed", "template": "narrow", "tool": "refund",
        "rule_id": "r", "base_version": "a", "candidate_version": "b", "content": "",
        "scope": scope.to_json(), "reason": "", "feedback_ids": ["1", "2", "3", "4", "5"],
        "gates": {"passed": True}, "author": "x", "created_at": NOW,
    }  # fmt: skip
    base.update(kw)
    return Suggestion(**base)


def _report(**kw: Any) -> ShadowReport:
    base: dict[str, Any] = {
        "version": "b", "checks": 60, "disagreements": 8, "by_rule": {}, "by_change": {},
        "first_at": NOW - timedelta(hours=2), "last_at": NOW, "samples": [], "truncated": False,
        "unexpected": 0,
    }  # fmt: skip
    base.update(kw)
    return ShadowReport(**base)


def test_parse_defaults_and_roundtrip() -> None:
    lim = AutoLimits.parse({"ceilings": {"amount": 300}})
    assert (lim.min_feedback, lim.min_checks, lim.min_shadow_minutes) == (5, 50, 60)
    assert (lim.watch_minutes, lim.min_watch_calls) == (120, 20)
    assert (lim.max_error_rate, lim.max_mix_shift) == (0.2, 0.3)
    again = AutoLimits.parse(lim.to_json())
    assert again == lim
    assert lim.to_json()["ceilings"] == {"amount": 300} and lim.to_json()["equals"] == {}


@pytest.mark.parametrize(
    "raw",
    [
        {"nope": 1},
        {"min_feedback": 2},
        {"max_error_rate": 1.5},
        {"max_mix_shift": -0.1},
        {"ceilings": {"amount": -1}},
        {"ceilings": {"amount": float("nan")}},
        {"ceilings": {"amount": True}},
        {"equals": {"category": []}},
        {"equals": {"cat egory": ["x"]}},
        {"equals": {"category": "damaged"}},
        {"min_checks": "50"},
        {"min_checks": 1.5},
        {"watch_minutes": 0},
    ],
)
def test_parse_refuses(raw: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        AutoLimits.parse(raw)


def test_scope_inside_limits_passes() -> None:
    assert scope_problems(LIMITS, _sug()) == []
    assert scope_problems(LIMITS, _sug({"category": "defective"}, {"amount": 300.0})) == []


@pytest.mark.parametrize(
    ("suggestion", "word"),
    [
        (_sug({}), "category"),  # no pin on a limited arg
        (_sug(maximum={}), "amount"),  # no ceiling on a limited arg
        (_sug(maximum={"amount": 301.0}), "amount"),  # ceiling above the limit
        (_sug({"category": "lost"}), "category"),  # a value not allowed
        (_sug(template="hold"), "narrow"),  # only narrowing is automatic
    ],
)
def test_scope_outside_limits_names_the_problem(suggestion: Suggestion, word: str) -> None:
    problems = scope_problems(LIMITS, suggestion)
    assert problems and any(word in p for p in problems)


def test_a_limit_with_no_bounds_never_passes() -> None:
    assert scope_problems(AutoLimits.parse({}), _sug())  # nothing bounds it: not automatic


def test_evidence_each_requirement() -> None:
    assert evidence_problems(LIMITS, _sug(), _report(), NOW) == []
    cases = {
        "feedback": (_sug(feedback_ids=["1", "2"]), _report()),
        "checks": (_sug(), _report(checks=49)),
        "unexpected": (_sug(), _report(unexpected=1)),
        "unexpected_none": (_sug(), _report(unexpected=None)),
        "truncated": (_sug(), _report(truncated=True)),
        "minutes": (_sug(), _report(first_at=NOW - timedelta(minutes=59))),
        "never": (_sug(), _report(first_at=None, checks=0)),
    }
    for name, (s, rep) in cases.items():
        assert evidence_problems(LIMITS, s, rep, NOW), name
    assert (
        evidence_problems(LIMITS, _sug(), _report(first_at=NOW - timedelta(minutes=60)), NOW) == []
    )
