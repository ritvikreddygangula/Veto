"""Thin adapter over cel-expr-python. The only module that imports the library."""

from __future__ import annotations

import functools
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
            "context": string_map,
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


def _is_unicode_safe(text: str) -> bool:
    """False for strings with lone UTF-16 surrogates, which crash the C++ engine (D-016)."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _escape(text: str) -> str:
    return text.encode("utf-8", "backslashreplace").decode("utf-8")


# Deeper input takes the recursive path. Each level of that path re-scans its children with
# a fresh depth budget, so nesting up to about 1,000 levels now converts where it used to hit
# RecursionError; far deeper input still fails closed. The API, the SDK and replay refuse
# nesting over 64 (veto.jsonsafe), so this only differs for in-process engine callers.
_FAST_PATH_MAX_DEPTH = 100


def _plain(value: Any, widen_ints: bool) -> bool:
    """True if _to_cel would return an equal value, so the value can be used as it is.

    Plain means built only from dict, list, str keys and JSON scalars, with nothing to
    widen or escape and no datetimes. Exact types only: subclasses and tuples take the
    slow path. Iterative, and cheap next to rebuilding: most stored args are plain, and
    converting them was most of each check's cost on long runs (D-019).
    """
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        v, depth = stack.pop()
        t = type(v)
        if t is str:
            if widen_ints and not v.isascii() and not _is_unicode_safe(v):
                return False
        elif t is int:
            if widen_ints and not _INT_MIN <= v <= _UINT_MAX:
                return False
        elif t is dict or t is list:
            if depth >= _FAST_PATH_MAX_DEPTH:
                return False
            if t is dict:
                for k in v:
                    if type(k) is not str or (
                        widen_ints and not k.isascii() and not _is_unicode_safe(k)
                    ):
                        return False
                stack.extend((x, depth + 1) for x in v.values())
            else:
                stack.extend((x, depth + 1) for x in v)
        elif not (v is None or t is float or t is bool):
            return False
    return True


@functools.lru_cache(maxsize=8192)
def _timestamp(value: datetime) -> Timestamp:
    """One Timestamp per instant. Runs repeat the same `at` values on every check."""
    ts = Timestamp()
    ts.FromDatetime(value.astimezone(UTC))
    return ts


def _to_cel(value: Any, *, widen_ints: bool = False) -> Any:
    """Convert nested datetimes to protobuf Timestamps.

    The library rejects a raw datetime inside a map or list but accepts a Timestamp
    message there, and treats it as a native CEL timestamp (D-013).

    With widen_ints, ints outside int64 and uint64 become floats (D-015), and strings
    with lone surrogates are escaped (D-016). This is used for history, attempts and
    run, so one odd value stored earlier in a run cannot fail every later call. The
    current call is checked by _check_call and fails closed instead.
    """
    # Exact types first: this runs for every value in every history entry on every check,
    # and the isinstance checks against Mapping below are slow ABC checks (D-019).
    t = type(value)
    if t is str:
        if widen_ints and not value.isascii() and not _is_unicode_safe(value):
            return _escape(value)
        return value
    if value is None or t is float or t is bool:
        return value
    if t is int:
        if widen_ints and not _INT_MIN <= value <= _UINT_MAX:
            return _widen_int(value)
        return value
    if t is datetime:
        if value.tzinfo is None:
            raise CelEvalError("datetime must be timezone-aware")
        return _timestamp(value)
    if t is dict:
        if _plain(value, widen_ints):
            return value
        return {
            _to_cel(k, widen_ints=widen_ints): _to_cel(v, widen_ints=widen_ints)
            for k, v in value.items()
        }
    if t is list:
        if _plain(value, widen_ints):
            return value
        return [_to_cel(v, widen_ints=widen_ints) for v in value]
    # Subclasses, tuples and other mappings take the general path.
    if widen_ints and isinstance(value, str) and not _is_unicode_safe(value):
        return _escape(value)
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
        return _timestamp(value)
    if isinstance(value, Mapping):
        return {
            _to_cel(k, widen_ints=widen_ints): _to_cel(v, widen_ints=widen_ints)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [_to_cel(v, widen_ints=widen_ints) for v in value]
    return value


def _check_call(value: Any) -> None:
    """Refuse values in the call being checked that would mislead or crash the engine.

    NaN and infinity compare false with every number, so `amount > 500.0` would let a
    NaN amount through (D-014). Lone surrogates crash the C++ engine (D-016).
    """
    if isinstance(value, float) and not math.isfinite(value):
        raise CelEvalError("non-finite number (NaN or infinity) in call args")
    if isinstance(value, str) and not _is_unicode_safe(value):
        raise CelEvalError("invalid unicode (lone surrogate) in call")
    if isinstance(value, Mapping):
        for k, v in value.items():
            _check_call(k)
            _check_call(v)
    elif isinstance(value, list | tuple):
        for v in value:
            _check_call(v)


def make_activation(env: CelEnv, data: Mapping[str, Any]) -> CelActivation:
    now = data.get("now")
    if isinstance(now, datetime) and now.tzinfo is None:
        raise CelEvalError("datetime must be timezone-aware")
    try:
        _check_call(data.get("call"))
        _check_call(data.get("context"))
        converted = {
            k: v if k == "now" else _to_cel(v, widen_ints=k not in ("call", "context"))
            for k, v in data.items()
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
