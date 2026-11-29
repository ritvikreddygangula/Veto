from __future__ import annotations

from datetime import UTC, datetime

import pytest

from veto.engine.cel import (
    CelCompileError,
    CelEvalError,
    compile_bool,
    eval_bool,
    make_activation,
    new_env,
)

NOW = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)


def activation(env: object, args: dict[str, object] | None = None) -> object:
    return make_activation(
        env,
        {
            "call": {"tool": "t", "args": args or {}},
            "run": {},
            "history": [],
            "attempts": [],
            "now": NOW,
        },
    )


def test_compile_rejects_syntax_error() -> None:
    with pytest.raises(CelCompileError, match="Syntax error"):
        compile_bool(new_env(), "call.tool ==")


def test_compile_rejects_non_bool_return() -> None:
    with pytest.raises(CelCompileError, match="bool"):
        compile_bool(new_env(), "1 + 1")


def test_compile_accepts_dyn() -> None:
    expr = compile_bool(new_env(), "call.args.flag")
    assert expr.source == "call.args.flag"


def test_eval_non_bool_dyn_result() -> None:
    env = new_env()
    expr = compile_bool(env, "call.args.flag")
    with pytest.raises(CelEvalError, match="expected bool, got STRING"):
        eval_bool(expr, activation(env, {"flag": "yes"}))


def test_unknown_variable_rejected_at_compile() -> None:
    with pytest.raises(CelCompileError, match="undeclared reference to 'foo'"):
        compile_bool(new_env(), "foo == 1")


def test_compile_error_is_not_a_runtime_error() -> None:
    with pytest.raises(CelCompileError) as info:
        compile_bool(new_env(), "(")
    assert not isinstance(info.value, RuntimeError)
    assert "[INVALID_ARGUMENT]" not in str(info.value)


def test_eval_dyn_bool_true() -> None:
    env = new_env()
    expr = compile_bool(env, "call.args.flag")
    assert eval_bool(expr, activation(env, {"flag": True})) is True


def test_naive_datetime_is_rejected() -> None:
    env = new_env()
    with pytest.raises(CelEvalError, match="timezone"):
        make_activation(env, {"now": datetime(2026, 1, 1)})


def test_unconvertible_value_raises_eval_error() -> None:
    env = new_env()
    expr = compile_bool(env, "call.args.x == 1")
    with pytest.raises(CelEvalError):
        eval_bool(expr, activation(env, {"x": object()}))
