"""Thin adapter over cel-expr-python. The only module that imports the library."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from cel_expr_python import cel

CelEnv = Any
CelActivation = Any


class CelCompileError(Exception):
    """An expression failed to parse or type-check, or does not return a bool."""


class CelEvalError(Exception):
    """An evaluation failed, or produced something other than a bool."""


class CompiledExpr:
    """Opaque wrapper around a compiled CEL expression."""

    def __init__(self, source: str, expression: Any) -> None:
        self.source = source
        self._expression = expression


def new_env() -> CelEnv:
    string_map = cel.Type.Map(cel.Type.STRING, cel.Type.DYN)
    return cel.NewEnv(
        variables={
            "call": string_map,
            "run": string_map,
            "history": cel.Type.List(string_map),
            "attempts": cel.Type.List(string_map),
            "now": cel.Type.TIMESTAMP,
        }
    )


def compile_bool(env: CelEnv, source: str) -> CompiledExpr:
    return CompiledExpr(source, env.compile(source))


def _to_cel(value: Any) -> Any:
    """Convert nested datetimes, which the library rejects inside maps, to RFC 3339 strings."""
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if isinstance(value, Mapping):
        return {k: _to_cel(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_to_cel(v) for v in value]
    return value


def make_activation(env: CelEnv, data: Mapping[str, Any]) -> CelActivation:
    converted = {k: _to_cel(v) if k != "now" else v for k, v in data.items()}
    return env.Activation(converted)


def eval_bool(expr: CompiledExpr, activation: CelActivation) -> bool:
    value = expr._expression.eval(activation)
    if value.type() == cel.Type.ERROR:
        raise CelEvalError(str(value.value()))
    result = value.value()
    if not isinstance(result, bool):
        raise CelEvalError(f"expected bool, got {value.type().name()}")
    return result
