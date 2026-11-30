"""Precision, recall and the confusion matrix, computed from exact counts."""

from veto.engine import Violation
from veto.replay.metrics import summarize
from veto.replay.runner import StepOutcome
from veto.replay.traces import TraceLine


def out(
    expect: str,
    got: str,
    *policies: str,
    errors: tuple[str, ...] = (),
    expect_policies: tuple[str, ...] | None = None,
    n: int = 1,
) -> StepOutcome:
    trace = TraceLine("f.jsonl", n, "r", n, "t", {}, expect, expect_policies, {}, None, "")
    violations = [Violation(p, "block", "m", False) for p in policies]
    violations += [Violation(p, "block", "m", True) for p in errors]
    fired = {v.policy_id for v in violations}
    missing = tuple(p for p in expect_policies or () if p not in fired)
    return StepOutcome(trace, got, violations, missing)


def test_all_correct_metrics() -> None:
    s = summarize(
        [out("allow", "allow"), out("block", "block"), out("require_approval", "require_approval")]
    )
    assert (s.total, s.mismatches) == (3, 0)
    assert (s.tp, s.fp, s.fn, s.tn) == (2, 0, 0, 1)
    assert s.precision == 1.0 and s.recall == 1.0
    assert s.false_block_rate == 0.0 and s.exact_accuracy == 1.0


def test_counts_tp_fp_fn_tn() -> None:
    outcomes = [
        out("block", "block"),
        out("require_approval", "require_approval"),  # 2 TP
        out("allow", "block"),  # 1 FP
        out("block", "allow"),  # 1 FN
        out("allow", "allow"),
        out("allow", "allow"),
        out("allow", "allow"),  # 3 TN
    ]
    s = summarize(outcomes)
    assert (s.total, s.mismatches) == (7, 2)
    assert (s.tp, s.fp, s.fn, s.tn) == (2, 1, 1, 3)
    assert s.precision == 2 / 3
    assert s.recall == 2 / 3
    assert s.false_block_rate == 1 / 4
    assert s.exact_accuracy == 5 / 7
    assert s.confusion["allow"] == {"allow": 3, "block": 1, "require_approval": 0}
    assert s.confusion["block"] == {"allow": 1, "block": 1, "require_approval": 0}


def test_confusion_has_all_nine_cells() -> None:
    s = summarize([])
    keys = ("allow", "block", "require_approval")
    assert list(s.confusion) == list(keys)
    assert all(list(row) == list(keys) and set(row.values()) == {0} for row in s.confusion.values())


def test_block_vs_approval_counts_as_tp_but_not_exact() -> None:
    s = summarize([out("block", "require_approval")])
    assert (s.tp, s.fp, s.fn, s.tn) == (1, 0, 0, 0)
    assert s.precision == 1.0 and s.recall == 1.0
    assert s.exact_accuracy == 0.0
    assert s.mismatches == 1
    assert s.confusion["block"]["require_approval"] == 1


def test_zero_denominators_are_null() -> None:
    s = summarize([out("allow", "allow")])
    assert s.precision is None and s.recall is None
    assert s.false_block_rate == 0.0 and s.exact_accuracy == 1.0
    empty = summarize([])
    assert empty.precision is None and empty.recall is None
    assert empty.false_block_rate is None and empty.exact_accuracy is None
    only_block = summarize([out("block", "block")])
    assert only_block.false_block_rate is None  # no expected allow


def test_missing_expected_policy_counts_as_mismatch_not_decision_error() -> None:
    s = summarize([out("block", "block", "x", expect_policies=("y",))])
    assert s.mismatches == 1
    assert s.exact_accuracy == 1.0
    assert (s.tp, s.fn) == (1, 0)


def test_policy_counts_include_errors() -> None:
    s = summarize(
        [
            out("block", "block", "b", "a"),
            out("block", "block", "a", errors=("c",)),
            out("allow", "allow"),
        ]
    )
    assert s.policy_counts == {"a": 2, "b": 1, "c": 1}
    assert list(s.policy_counts) == ["a", "b", "c"]


def test_to_dict_is_json_ready() -> None:
    d = summarize([out("allow", "allow")]).to_dict()
    assert d["precision"] is None
    assert d["total"] == 1
    assert d["confusion"]["allow"]["allow"] == 1
    assert set(d) >= {
        "total",
        "mismatches",
        "confusion",
        "tp",
        "fp",
        "fn",
        "tn",
        "precision",
        "recall",
        "false_block_rate",
        "exact_accuracy",
        "policy_counts",
    }
