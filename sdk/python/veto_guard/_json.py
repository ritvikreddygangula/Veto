"""Turn a guarded call's arguments and return value into JSON the server accepts."""

from __future__ import annotations

import inspect
import json
from collections.abc import Mapping
from typing import Any

from veto_guard.errors import VetoRequestError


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
            out.update(value)
        elif kind is inspect.Parameter.VAR_POSITIONAL:
            out[name] = list(value)
        else:
            out[name] = value
    try:
        normalized: dict[str, Any] = _round_trip(out)
    except (TypeError, ValueError, RecursionError) as exc:
        raise VetoRequestError(
            None, "invalid_args", f"tool arguments are not JSON: {exc}"
        ) from None
    return normalized


def shape_result(value: object) -> dict[str, Any]:
    """The result object to report. Never raises: anything odd degrades to {"value": str}."""
    if value is None:
        return {}
    try:
        shaped = _round_trip(value)
    except Exception:
        return {"value": _safe_str(value)}
    if isinstance(value, dict):
        result: dict[str, Any] = shaped
        return result
    return {"value": shaped}


def _round_trip(value: object) -> Any:
    return json.loads(json.dumps(value, default=str, allow_nan=False))


def _safe_str(value: object) -> str:
    for render in (str, repr):
        try:
            return render(value)
        except Exception:
            continue
    return f"<unprintable {type(value).__name__}>"
