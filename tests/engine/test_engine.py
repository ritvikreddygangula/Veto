import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from veto.engine import Attempt, Call, Engine, HistoryEntry, RunState
from veto.policy import Policy, PolicyError, PolicySet

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
NOW = T0 + timedelta(minutes=5)


def pol(
    pid: str,
    violation: str,
    *,
    tools: tuple[str, ...] = ("t",),
    effect: Any = "block",
    on_error: Any = "violate",
    source: str = "p.yaml",
) -> Policy:
    return Policy(
        id=pid,
        description="",
        tools=tools,
        effect=effect,
        violation=violation,
        message=f"msg {pid}",
        on_error=on_error,
        source=source,
    )


def engine(*policies: Policy, slow_eval_warn_ms: float = 50.0) -> Engine:
    ps = PolicySet(tuple(policies), "sha256:abc123abc123")
    return Engine.from_policy_set(ps, slow_eval_warn_ms=slow_eval_warn_ms)


def call(tool: str = "t", **args: Any) -> Call:
    return Call(run_id="r", agent_id="a", tool=tool, args=dict(args))


def state(
    history: list[HistoryEntry] | None = None, attempts: list[Attempt] | None = None
) -> RunState:
    return RunState("r", T0, history or [], attempts or [])


def test_no_applicable_policies_allows() -> None:
    d = engine(pol("p", "true", tools=("other",))).evaluate(call(), state(), NOW)
    assert d.decision == "allow"
    assert d.violations == []


def test_wildcard_applies_to_any_tool() -> None:
    e = engine(pol("p", "true", tools=("*",)))
    assert e.evaluate(call("anything"), state(), NOW).decision == "block"


def test_block_beats_approval() -> None:
    e = engine(
        pol("a", "true", effect="require_approval"),
        pol("b", "true", effect="block"),
    )
    d = e.evaluate(call(), state(), NOW)
    assert d.decision == "block"
    assert [v.policy_id for v in d.violations] == ["a", "b"]


def test_approval_without_block() -> None:
    e = engine(pol("a", "true", effect="require_approval"))
    assert e.evaluate(call(), state(), NOW).decision == "require_approval"


def test_warn_never_changes_decision() -> None:
    d = engine(pol("w", "true", effect="warn")).evaluate(call(), state(), NOW)
    assert d.decision == "allow"
    assert [(v.policy_id, v.effect, v.error) for v in d.violations] == [("w", "warn", False)]


def test_false_violation_is_not_reported() -> None:
    assert engine(pol("p", "false")).evaluate(call(), state(), NOW).violations == []


def test_eval_error_violates_by_default() -> None:
    d = engine(pol("p", "call.args.missing > 1")).evaluate(call(), state(), NOW)
    assert d.decision == "block"
    assert d.violations[0].error is True
    assert d.violations[0].message == "msg p"


def test_on_error_ignore_skips_only_that_policy() -> None:
    e = engine(
        pol("bad", "call.args.missing > 1", on_error="ignore"),
        pol("good", "true", effect="require_approval"),
    )
    d = e.evaluate(call(), state(), NOW)
    assert d.decision == "require_approval"
    assert [v.policy_id for v in d.violations] == ["good"]


def test_huge_int_arg_fails_closed() -> None:
    e = engine(pol("p", "call.args.amount > 5.0"))
    d = e.evaluate(call(amount=10**30), state(), NOW)
    assert d.decision == "block"
    assert d.violations[0].error is True


def test_huge_int_arg_with_ignore_allows() -> None:
    e = engine(pol("p", "call.args.amount > 5.0", on_error="ignore"))
    assert e.evaluate(call(amount=10**30), state(), NOW).decision == "allow"


def test_non_bool_result_is_an_error() -> None:
    e = engine(pol("p", "call.args.x"))
    d = e.evaluate(call(x="str"), state(), NOW)
    assert d.violations[0].error is True


def test_unconvertible_args_fail_closed_never_raise() -> None:
    e = engine(pol("p", "call.args.x == 1"), pol("q", "call.args.x == 1", on_error="ignore"))
    d = e.evaluate(call(x=object()), state(), NOW)
    assert d.decision == "block"
    assert [v.policy_id for v in d.violations] == ["p"]
    assert d.violations[0].error is True


def test_naive_now_fails_closed_never_raise() -> None:
    e = engine(pol("p", "true"))
    d = e.evaluate(call(), state(), datetime(2026, 1, 1))
    assert d.decision == "block"
    assert d.violations[0].error is True


def test_compile_error_names_file_and_policy() -> None:
    with pytest.raises(PolicyError) as ei:
        engine(pol("p", "1 +", source="f.yaml"))
    assert ei.value.file == "f.yaml"
    assert ei.value.policy_id == "p"
    assert "invalid violation expression" in ei.value.reason


def test_policy_version_exposed() -> None:
    e = engine(pol("p", "true"))
    assert e.policy_version == "sha256:abc123abc123"
    assert [p.id for p in e.policies] == ["p"]
    assert e.evaluate(call(), state(), NOW).policy_version == "sha256:abc123abc123"


def test_slow_eval_logs_warning(caplog: pytest.LogCaptureFixture) -> None:
    e = engine(pol("p", "true"), slow_eval_warn_ms=0.0)
    with caplog.at_level(logging.WARNING, logger="veto.engine"):
        e.evaluate(call(), state(), NOW)
    recs = [
        r
        for r in caplog.records
        if r.name == "veto.engine" and r.levelno == logging.WARNING and hasattr(r, "policy_id")
    ]
    assert len(recs) == 1
    assert recs[0].policy_id == "p"  # type: ignore[attr-defined]
    assert recs[0].duration_ms >= 0  # type: ignore[attr-defined]


def test_fast_eval_does_not_warn(caplog: pytest.LogCaptureFixture) -> None:
    e = engine(pol("p", "true"))
    with caplog.at_level(logging.WARNING, logger="veto.engine"):
        e.evaluate(call(), state(), NOW)
    assert caplog.records == []


def test_run_call_count_and_now_visible() -> None:
    e = engine(
        pol("count", "run.call_count >= 2", effect="warn"),
        pol("age", 'now - run.started_at > duration("1h")', effect="warn"),
    )
    att = [Attempt("t", {}, "allow", T0), Attempt("t", {}, "allow", T0)]
    d = e.evaluate(call(), state(attempts=att), NOW)
    assert [v.policy_id for v in d.violations] == ["count"]
    d = e.evaluate(call(), state(), T0 + timedelta(hours=2))
    assert [v.policy_id for v in d.violations] == ["age"]


def test_history_timestamps_are_native() -> None:
    e = engine(
        pol("recent", 'history.filter(h, now - h.at < duration("60s")).size() >= 1', effect="warn")
    )
    h = HistoryEntry("c1", "t", {}, "succeeded", {}, NOW - timedelta(seconds=10))
    assert e.evaluate(call(), state(history=[h]), NOW).violations
    old = HistoryEntry("c1", "t", {}, "succeeded", {}, NOW - timedelta(minutes=10))
    assert not e.evaluate(call(), state(history=[old]), NOW).violations


def test_unexpected_exception_is_handled_and_logged_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import veto.engine.engine as mod

    def boom(*a: object, **k: object) -> bool:
        raise RuntimeError("boom")

    monkeypatch.setattr(mod, "eval_bool", boom)
    e = engine(pol("p", "true"))
    with caplog.at_level(logging.ERROR, logger="veto.engine"):
        d = e.evaluate(call(), state(), NOW)
    assert d.violations[0].error is True
    errs = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errs) == 1
    assert errs[0].policy_id == "p"  # type: ignore[attr-defined]


def test_does_not_mutate_inputs() -> None:
    c = call(a={"b": 1})
    engine(pol("p", "true")).evaluate(c, state(), NOW)
    assert c.args == {"a": {"b": 1}}


def test_slow_input_build_logs_warning(caplog: pytest.LogCaptureFixture) -> None:
    """Converting history for CEL happens outside the per-policy timer, so it is timed too.

    Review measured 2.4 s per check from a run with large args while the per-policy
    warnings reported only 145 ms.
    """
    e = engine(pol("p", "true"), slow_eval_warn_ms=0.0)
    with caplog.at_level(logging.WARNING, logger="veto.engine"):
        e.evaluate(call(), state(), NOW)
    recs = [r for r in caplog.records if r.getMessage().startswith("building policy input")]
    assert len(recs) == 1
    assert recs[0].duration_ms >= 0  # type: ignore[attr-defined]
    assert recs[0].history_len == 0  # type: ignore[attr-defined]
    assert recs[0].run_id == call().run_id  # type: ignore[attr-defined]
