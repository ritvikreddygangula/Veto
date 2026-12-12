"""The counting rules of the shadow report (D-045), on plain records."""

from datetime import UTC, datetime, timedelta

from veto.engine import Violation
from veto.shadow import build_report
from veto.state.base import CallRecord, ShadowResult

T0 = datetime(2026, 1, 1, tzinfo=UTC)
CAND = "sha256:cand00000000"


def _v(*ids: str) -> list[Violation]:
    return [Violation(i, "require_approval", "m", False) for i in ids]


def _call(
    n: int,
    decision: str,
    rules: tuple[str, ...],
    cand_decision: str,
    cand_rules: tuple[str, ...],
    version: str = CAND,
) -> CallRecord:
    return CallRecord(
        call_id=f"call_{n:03d}",
        run_id=f"r{n}",
        seq=1,
        tool="refund",
        args={},
        decision=decision,
        violations=_v(*rules),
        policy_version="sha256:active000000",
        status="allowed",
        result={},
        idempotency_key=None,
        latency_us=1,
        created_at=T0 + timedelta(minutes=n),
        reported_at=None,
        shadow=ShadowResult(version, cand_decision, _v(*cand_rules)),
    )


def test_counts_disagreements_by_rule_and_by_change() -> None:
    rows = [
        _call(1, "require_approval", ("held",), "allow", ()),
        _call(2, "require_approval", ("held",), "allow", ()),
        _call(3, "allow", (), "block", ("hard",)),
    ]
    rep = build_report(CAND, checks=5, disagreements=3, first_at=T0, last_at=T0, rows=rows)
    assert (rep.checks, rep.disagreements) == (5, 3)
    assert rep.by_rule == {"held": 2, "hard": 1}
    assert rep.by_change == {"require_approval -> allow": 2, "allow -> block": 1}
    assert rep.truncated is False


def test_a_rule_that_fires_on_both_sides_is_not_counted() -> None:
    rows = [_call(1, "block", ("a", "b"), "allow", ("a",))]
    rep = build_report(CAND, checks=1, disagreements=1, first_at=T0, last_at=T0, rows=rows)
    assert rep.by_rule == {"b": 1}


def test_a_call_where_only_the_rules_differ_is_not_a_disagreement() -> None:
    rows = [_call(1, "allow", ("w1",), "allow", ("w2",))]
    rep = build_report(CAND, checks=1, disagreements=0, first_at=T0, last_at=T0, rows=rows)
    assert rep.disagreements == 0 and rep.by_rule == {} and rep.samples == []


def test_rows_of_another_version_are_ignored() -> None:
    rows = [_call(1, "allow", (), "block", ("x",), version="sha256:other0000000")]
    rep = build_report(CAND, checks=0, disagreements=0, first_at=None, last_at=None, rows=rows)
    assert rep.by_rule == {} and rep.samples == []


def test_samples_are_newest_first_and_capped() -> None:
    rows = [_call(n, "allow", (), "block", ("x",)) for n in range(1, 6)]
    rep = build_report(CAND, checks=5, disagreements=5, first_at=T0, last_at=T0, rows=rows, limit=2)
    assert [s.call_id for s in rep.samples] == ["call_005", "call_004"]
    s = rep.samples[0]
    assert (s.active_decision, s.candidate_decision) == ("allow", "block")
    assert (s.active_rules, s.candidate_rules) == ([], ["x"])


def test_more_disagreements_than_rows_means_truncated() -> None:
    rows = [_call(1, "allow", (), "block", ("x",))]
    rep = build_report(CAND, checks=9, disagreements=4, first_at=T0, last_at=T0, rows=rows)
    assert rep.truncated is True and rep.disagreements == 4


def test_nothing_shadowed_gives_zeros() -> None:
    rep = build_report(CAND, checks=0, disagreements=0, first_at=None, last_at=None, rows=[])
    assert (rep.checks, rep.disagreements, rep.first_at, rep.last_at) == (0, 0, None, None)
    assert rep.by_rule == {} and rep.by_change == {} and rep.samples == []


def test_unexpected_counts_only_real_disagreements_the_predicate_rejects() -> None:
    rows = [
        _call(1, "require_approval", ("held",), "allow", ()),
        _call(2, "require_approval", ("held",), "allow", ()),
        _call(3, "allow", (), "block", ("hard",)),
        _call(4, "allow", (), "allow", ()),  # not a disagreement: never counted
    ]
    rep = build_report(
        CAND,
        checks=9,
        disagreements=3,
        first_at=T0,
        last_at=T0,
        rows=rows,
        expected=lambda r: r.call_id != "call_003",
    )
    assert rep.unexpected == 1


def test_unexpected_is_none_without_a_predicate() -> None:
    rows = [_call(1, "require_approval", ("held",), "allow", ())]
    rep = build_report(CAND, checks=1, disagreements=1, first_at=T0, last_at=T0, rows=rows)
    assert rep.unexpected is None
