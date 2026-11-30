"""Turn a guarded call's arguments and return value into JSON the server accepts."""

from __future__ import annotations

import inspect
import json
import math
from collections.abc import Mapping
from typing import Any

from veto_guard.errors import VetoRequestError

# The server's strict JSON rules (veto.jsonsafe), copied because this package never imports
# the server. Anything outside them is refused with a 400, so check before sending.
MAX_BYTES = 1_048_576
BODY_BUDGET = MAX_BYTES - 1024  # room for the rest of the request around args or result
INT_MIN = -(2**63)
INT_MAX = 2**64 - 1
MAX_DEPTH = 64  # objects and arrays, counting the outermost one
MAX_TEXT = 4096  # a degraded result keeps this many characters


def encode_args(
    sig: inspect.Signature, args: tuple[Any, ...], kwargs: Mapping[str, Any]
) -> dict[str, Any]:
    """Bind a call to its signature and return the args object to send.

    `**kwargs` keys are flattened into the top level so policies can read `args.amount`
    whichever way the tool was declared. `*args` is sent as a list under its own name.
    A call that does not fit the signature raises TypeError, as calling the function would.
    """
    bound = sig.bind(*args, **kwargs)
    bound.apply_defaults()
    out: dict[str, Any] = {}
    for name, value in bound.arguments.items():
        kind = sig.parameters[name].kind
        if kind is inspect.Parameter.VAR_KEYWORD:
            clash = sorted(set(value) & set(bound.arguments))
            if clash:
                # `def f(*items, **kw)` called as f(1, items="x"): flattening would hide the
                # positional values from the policy while the function still gets them.
                raise VetoRequestError(
                    None, "invalid_args", f"keyword argument {clash[0]!r} shadows a parameter"
                )
            out.update(value)
        elif kind is inspect.Parameter.VAR_POSITIONAL:
            out[name] = list(value)
        else:
            out[name] = value
    return normalize_args(out)


def normalize_args(args: Mapping[str, Any]) -> dict[str, Any]:
    """JSON-normalize args, or raise VetoRequestError for anything the server would refuse."""
    try:
        normalized: dict[str, Any] = _round_trip(args)
    except (TypeError, ValueError, RecursionError) as exc:
        raise VetoRequestError(
            None, "invalid_args", f"tool arguments are not JSON: {exc}"
        ) from None
    reason = unsafe_reason(normalized)
    if reason:
        raise VetoRequestError(None, "invalid_args", f"tool arguments refused: {reason}")
    return normalized


def check_result(result: Mapping[str, Any]) -> None:
    """Raise VetoRequestError if the server would refuse this result object."""
    reason = unsafe_reason(result)
    if reason:
        raise VetoRequestError(None, "invalid_result", f"result refused: {reason}")


def shape_result(value: object) -> dict[str, Any]:
    """The result object to report. Never raises: anything odd degrades to {"value": str}."""
    if value is None:
        return {}
    try:
        shaped = _round_trip(value)
        result: dict[str, Any] = shaped if isinstance(value, dict) else {"value": shaped}
        if unsafe_reason(result) is None:
            return result
    except Exception:
        pass
    return {"value": _clip(_safe_str(value))}


def unsafe_reason(root: Any) -> str | None:
    """Why the server would refuse this JSON value, or None. Iterative, so depth is safe."""
    stack: list[tuple[Any, int]] = [(root, 1)]
    while stack:
        value, depth = stack.pop()
        if value is None or isinstance(value, bool):
            continue
        if isinstance(value, int):
            if not INT_MIN <= value <= INT_MAX:
                return "integer out of range"
        elif isinstance(value, float):
            if not math.isfinite(value):
                return "non-finite number"
        elif isinstance(value, str):
            reason = _text_reason(value)
            if reason:
                return reason
        elif isinstance(value, dict | list):
            if depth > MAX_DEPTH:
                return f"nested deeper than {MAX_DEPTH} levels"
            if isinstance(value, dict):
                for key in value:
                    reason = _text_reason(key)
                    if reason:
                        return reason
                stack.extend((v, depth + 1) for v in value.values())
            else:
                stack.extend((v, depth + 1) for v in value)
    if len(json.dumps(root, ensure_ascii=False).encode("utf-8")) > BODY_BUDGET:
        return f"larger than {BODY_BUDGET} bytes"
    return None


def _text_reason(text: str) -> str | None:
    if "\x00" in text:
        return "NUL character in a string"
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return "lone surrogate in a string"
    return None


def _clip(text: str) -> str:
    """A string the server accepts: no NUL, no lone surrogates, at most MAX_TEXT characters."""
    text = text.replace("\x00", "\\x00").encode("utf-8", "backslashreplace").decode("utf-8")
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "..."


def _round_trip(value: object) -> Any:
    return json.loads(json.dumps(value, default=str, allow_nan=False))


def _safe_str(value: object) -> str:
    for render in (str, repr):
        try:
            return render(value)
        except Exception:
            continue
    return f"<unprintable {type(value).__name__}>"
