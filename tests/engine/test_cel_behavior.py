"""Facts about cel-expr-python 0.1.4 that the engine relies on, checked through the adapter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from veto.engine.cel import (
    CelEvalError,
    compile_bool,
    eval_bool,
    make_activation,
    new_env,
)

NOW = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)


def run(source: str, **overrides: Any) -> bool:
    env = new_env()
    data: dict[str, Any] = {
        "call": {"tool": "t", "args": {}},
        "run": {},
        "history": [],
        "attempts": [],
        "now": NOW,
    }
    data.update(overrides)
    return eval_bool(compile_bool(env, source), make_activation(env, data))


def call_with(args: dict[str, Any]) -> dict[str, Any]:
    return {"call": {"tool": "t", "args": args}}


def test_int_and_double_compare_natively() -> None:
    """An int arg compares against a double literal with no normalization."""
    src = "call.args.amount > 500.0"
    assert run(src, **call_with({"amount": 500})) is False
    assert run(src, **call_with({"amount": 500.0})) is False
    assert run(src, **call_with({"amount": 501})) is True


def test_missing_key_is_eval_error() -> None:
    """A missing map key is returned as an ERROR value, which the adapter raises."""
    with pytest.raises(CelEvalError, match="Key not found"):
        run("call.args.amount > 500.0", **call_with({}))


def test_has_guards_missing_key() -> None:
    """has() on a missing key is False and does not error."""
    assert run("has(call.args.amount)", **call_with({})) is False
    assert run("has(call.args.amount)", **call_with({"amount": 1})) is True


def test_exists_over_history() -> None:
    """exists() works over a list of maps."""
    history = [{"tool": "search"}, {"tool": "lookup_order"}]
    assert run('history.exists(h, h.tool == "lookup_order")', history=history) is True
    assert run('history.exists(h, h.tool == "refund")', history=history) is False


def test_filter_size_and_map_equality() -> None:
    """Maps compare structurally, so attempts can be filtered on equal args."""
    args = {"order": "o1", "amount": 5.0}
    attempts = [{"args": dict(args)}, {"args": dict(args)}, {"args": {"order": "o2"}}]
    src = "attempts.filter(a, a.args == call.args).size() >= 2"
    assert run(src, attempts=attempts, **call_with(args)) is True
    assert run(src, attempts=attempts[1:], **call_with(args)) is False


def test_datetime_becomes_timestamp() -> None:
    """Aware datetimes in nested data work with timestamp(); `now` is a native timestamp."""
    src = 'now - timestamp(history[0].at) < duration("60s")'
    recent = [{"at": NOW - timedelta(seconds=30)}]
    old = [{"at": NOW - timedelta(seconds=90)}]
    assert run(src, history=recent) is True
    assert run(src, history=old) is False


def test_nested_datetime_is_not_a_native_timestamp() -> None:
    """The library cannot take a datetime inside a map, so the adapter sends an RFC 3339 string.

    This means `now - h.at` fails with a no-matching-overload error: policies must
    write `timestamp(h.at)`. A native fix needs protobuf's Timestamp (not a dependency).
    """
    with pytest.raises(CelEvalError, match="No matching overloads"):
        run('now - history[0].at < duration("60s")', history=[{"at": NOW}])


def test_top_level_now_is_a_native_timestamp() -> None:
    """`now` is typed TIMESTAMP, so it supports arithmetic directly."""
    assert run('now - timestamp("2026-11-29T11:59:00Z") == duration("60s")') is True


def test_ends_with_on_dyn_string() -> None:
    """String methods work on a dyn value pulled from args."""
    assert run('call.args.path.endsWith(".env")', **call_with({"path": "/a/.env"})) is True
    assert run('call.args.path.endsWith(".env")', **call_with({"path": "/a/b"})) is False


def test_type_mismatch_is_eval_error() -> None:
    """Comparing a string to a double is an ERROR value, not an exception or False."""
    with pytest.raises(CelEvalError, match="No matching overloads"):
        run("call.args.amount > 500.0", **call_with({"amount": "x"}))


def test_huge_int_is_eval_error() -> None:
    """An int outside int64 surfaces as CelEvalError, never another exception type."""
    with pytest.raises(CelEvalError, match="out of range"):
        run("call.args.amount > 500.0", **call_with({"amount": 10**30}))


def test_nested_args_are_reachable() -> None:
    """Lists and maps nested inside args can be indexed."""
    args = {"items": [{"sku": "A"}, {"sku": "B"}]}
    assert run('call.args.items[0].sku == "A"', **call_with(args)) is True
    assert run('call.args.items[1].sku == "A"', **call_with(args)) is False
