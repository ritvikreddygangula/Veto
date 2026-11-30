"""Strict JSON shared by the API and trace replay, so both refuse the same input.

Valid JSON can still break storage, reads or the CEL engine (D-014 to D-017).
"""

from __future__ import annotations

import json
import math
from typing import Any, NoReturn

ID_PATTERN = r"^[A-Za-z0-9_.:-]{1,128}$"
MAX_BYTES = 1_048_576
INT_MIN = -(2**63)
INT_MAX = 2**64 - 1
MAX_DEPTH = 64  # objects and arrays, counting the outermost one


class UnsafeJsonError(ValueError):
    """Valid or invalid JSON that Veto refuses. The message says what and where."""


def _refuse_constant(name: str) -> NoReturn:
    raise UnsafeJsonError(f"{name} is not allowed in JSON numbers")


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Refuse repeated keys: a proxy reading the first `tool` and Veto reading the last
    would see different calls."""
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise UnsafeJsonError(f"duplicate key {key!r} in JSON object")
        out[key] = value
    return out


def loads_strict(data: bytes | str) -> Any:
    """Parse JSON and refuse anything check_values refuses.

    Raises UnsafeJsonError for refused content and json.JSONDecodeError (also a
    ValueError) for malformed text.
    """
    try:
        value = json.loads(data, parse_constant=_refuse_constant, object_pairs_hook=_unique_keys)
    except RecursionError:
        raise UnsafeJsonError("JSON nested too deeply") from None
    check_values(value)
    return value


def check_values(root: Any) -> None:
    """Refuse values that are valid JSON but break storage, reads or the engine.

    - ints outside [-2**63, 2**64-1], which CEL cannot hold (D-015)
    - floats that overflowed to infinity, such as 1e400 (D-014)
    - strings or keys with lone surrogates, which crash the CEL engine (D-016), or with
      NUL characters, which Postgres text and jsonb refuse
    - nesting deeper than MAX_DEPTH, which overflows recursive copies

    Iterative, so it is safe at any depth the parser accepted.
    """
    stack: list[tuple[Any, str, int]] = [(root, "", 1)]
    while stack:
        value, path, depth = stack.pop()
        where = path or "body"
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            if not INT_MIN <= value <= INT_MAX:
                raise UnsafeJsonError(f"integer out of range at {where}")
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise UnsafeJsonError(f"number out of range at {where}")
        elif isinstance(value, str):
            _check_text(value, where)
        elif isinstance(value, dict | list):
            if depth > MAX_DEPTH:
                raise UnsafeJsonError(f"JSON nested deeper than {MAX_DEPTH} levels at {where}")
            if isinstance(value, dict):
                for key, item in value.items():
                    _check_text(key, f"{where} (key)")
                    stack.append((item, f"{path}.{key}" if path else key, depth + 1))
            else:
                for i, item in enumerate(value):
                    stack.append((item, f"{path}[{i}]", depth + 1))


def _check_text(text: str, where: str) -> None:
    if "\x00" in text:
        raise UnsafeJsonError(f"NUL character in string at {where}")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise UnsafeJsonError(f"invalid unicode (lone surrogate) at {where}") from None
