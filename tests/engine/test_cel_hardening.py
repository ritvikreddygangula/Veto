"""Adapter inputs found in review: each must give CelEvalError, never another exception."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from veto.engine.cel import CelEvalError, compile_bool, eval_bool, make_activation, new_env

NOW = datetime(2026, 11, 29, tzinfo=UTC)


def _data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "call": {"tool": "t", "args": {}},
        "run": {},
        "history": [],
        "attempts": [],
        "now": NOW,
    }
    data.update(overrides)
    return data


def _run(source: str, **overrides: Any) -> bool:
    env = new_env()
    return eval_bool(compile_bool(env, source), make_activation(env, _data(**overrides)))


def test_deeply_nested_args_is_eval_error() -> None:
    deep: dict[str, Any] = {}
    node = deep
    for _ in range(5000):
        node["x"] = {}
        node = node["x"]
    with pytest.raises(CelEvalError):
        _run("true", call={"tool": "t", "args": deep})


def test_datetime_overflowing_utc_is_eval_error() -> None:
    edge = datetime(9999, 12, 31, 23, tzinfo=timezone(timedelta(hours=-5)))
    with pytest.raises(CelEvalError):
        _run("true", history=[{"at": edge}])


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_number_in_call_args_is_eval_error(bad: float) -> None:
    """NaN compares false with everything, so `amount > 500.0` would pass a NaN refund."""
    with pytest.raises(CelEvalError, match="non-finite"):
        _run("call.args.amount > 500.0", call={"tool": "t", "args": {"amount": bad}})


def test_non_finite_number_nested_in_call_args_is_eval_error() -> None:
    with pytest.raises(CelEvalError, match="non-finite"):
        _run("true", call={"tool": "t", "args": {"items": [{"price": float("nan")}]}})


def test_iteration_budget_fails_closed() -> None:
    """cel-expr-python caps comprehension iterations per expression (about 10,000).

    Past it, evaluation errors, so the policy fails closed (D-009).
    """
    history = [{"tool": "x"} for _ in range(12_000)]
    with pytest.raises(CelEvalError, match=r"[Ii]teration budget"):
        _run('history.exists(h, h.tool == "z")', history=history)
    assert _run('history.exists(h, h.tool == "z")', history=history[:5000]) is False


def test_error_message_is_truncated() -> None:
    args = {"pad": "p" * 1_000_000, "x": 10**30}
    with pytest.raises(CelEvalError) as info:
        _run("call.args.x > 1", call={"tool": "t", "args": args})
    assert len(str(info.value)) <= 300
