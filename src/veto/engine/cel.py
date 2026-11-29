"""Thin adapter over cel-expr-python. The only module that imports the library."""

from __future__ import annotations

import math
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


_STATUSES = ("INVALID_ARGUMENT", "UNKNOWN", "NOT_FOUND", "INTERNAL", "OUT_OF_RANGE")
_MAX_MESSAGE = 240


def _clean(message: str) -> str:
    """Drop the library's status-code decoration and cap the length.

    Some library errors echo the whole input map, which can be megabytes long and
    contain argument values, so messages are cut to _MAX_MESSAGE characters.
    """
    text = message.strip()
    for status in _STATUSES:
        text = text.removeprefix(f"{status}: ")
        text = text.removesuffix(f" [{status}]")
    if len(text) > _MAX_MESSAGE:
        text = text[:_MAX_MESSAGE] + "... (truncated)"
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


_INT_MIN = -(2**63)
_UINT_MAX = 2**64 - 1


def _widen_int(value: int) -> float | str:
    """An int CEL cannot hold, as a float, or as text if it is too big even for that."""
    try:
        return float(value)
    except OverflowError:
        return str(value)


def _to_cel(value: Any, *, widen_ints: bool = False) -> Any:
    """Convert nested datetimes to protobuf Timestamps.

    The library rejects a raw datetime inside a map or list but accepts a Timestamp
    message there, and treats it as a native CEL timestamp (D-013).

    With widen_ints, ints outside int64 and uint64 become floats (D-015). This is used
    for history, attempts and run, so one odd value stored earlier in a run cannot
    fail every later call. The current call keeps its ints and fails closed instead.
    """
    if (
        widen_ints
        and isinstance(value, int)
        and not isinstance(value, bool)
        and not _INT_MIN <= value <= _UINT_MAX
    ):
        return _widen_int(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise CelEvalError("datetime must be timezone-aware")
        ts = Timestamp()
        ts.FromDatetime(value.astimezone(UTC))
        return ts
    if isinstance(value, Mapping):
        return {k: _to_cel(v, widen_ints=widen_ints) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_to_cel(v, widen_ints=widen_ints) for v in value]
    return value


def _reject_non_finite(value: Any) -> None:
    """NaN and infinity compare false with every number, so `amount > 500.0` would let
    a NaN amount through. They are refused in the call being checked (D-014)."""
    if isinstance(value, float) and not math.isfinite(value):
        raise CelEvalError("non-finite number (NaN or infinity) in call args")
    if isinstance(value, Mapping):
        for v in value.values():
            _reject_non_finite(v)
    elif isinstance(value, list | tuple):
        for v in value:
            _reject_non_finite(v)


def make_activation(env: CelEnv, data: Mapping[str, Any]) -> CelActivation:
    now = data.get("now")
    if isinstance(now, datetime) and now.tzinfo is None:
        raise CelEvalError("datetime must be timezone-aware")
    try:
        _reject_non_finite(data.get("call"))
        converted = {
            k: v if k == "now" else _to_cel(v, widen_ints=k != "call") for k, v in data.items()
        }
        return env.Activation(converted)
    except CelEvalError:
        raise
    except RecursionError as exc:
        raise CelEvalError("input nested too deeply") from exc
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
