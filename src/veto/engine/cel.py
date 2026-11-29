"""Thin adapter over cel-expr-python. The only module that imports the library."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from cel_expr_python import cel
from google.protobuf.timestamp_pb2 import Timestamp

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


def _clean(message: str) -> str:
    """Drop the library's status-code decoration, keeping the CEL error text."""
    text = message.strip()
    for status in ("INVALID_ARGUMENT", "UNKNOWN", "NOT_FOUND"):
        text = text.removeprefix(f"{status}: ")
        text = text.removesuffix(f" [{status}]")
    return text


def compile_bool(env: CelEnv, source: str) -> CompiledExpr:
    """Compile once at load time. Only BOOL and DYN return types are accepted."""
    try:
        expression = env.compile(source)
    except Exception as exc:  # the library raises RuntimeError for parse and check errors
        raise CelCompileError(_clean(str(exc))) from exc
    return_type = expression.return_type()
    if return_type not in (cel.Type.BOOL, cel.Type.DYN):
        raise CelCompileError(f"expression must return bool, got {return_type.name()}")
    return CompiledExpr(source, expression)


def _to_cel(value: Any) -> Any:
    """Convert nested datetimes to protobuf Timestamps.

    The library rejects a raw datetime inside a map or list but accepts a Timestamp
    message there, and treats it as a native CEL timestamp (D-013).
    """
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise CelEvalError("datetime must be timezone-aware")
        ts = Timestamp()
        ts.FromDatetime(value.astimezone(UTC))
        return ts
    if isinstance(value, Mapping):
        return {k: _to_cel(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_to_cel(v) for v in value]
    return value


def make_activation(env: CelEnv, data: Mapping[str, Any]) -> CelActivation:
    converted = {k: _to_cel(v) if k != "now" else v for k, v in data.items()}
    now = converted.get("now")
    if isinstance(now, datetime) and now.tzinfo is None:
        raise CelEvalError("datetime must be timezone-aware")
    try:
        return env.Activation(converted)
    except Exception as exc:
        raise CelEvalError(_clean(str(exc))) from exc


def eval_bool(expr: CompiledExpr, activation: CelActivation) -> bool:
    try:
        value = expr._expression.eval(activation)
    except Exception as exc:
        raise CelEvalError(_clean(str(exc))) from exc
    if value.type() == cel.Type.ERROR:
        raise CelEvalError(_clean(str(value.value())))
    result = value.value()
    if not isinstance(result, bool):
        raise CelEvalError(f"expected bool, got {value.type().name()}")
    return result
