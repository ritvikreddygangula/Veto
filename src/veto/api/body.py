"""Strict request body parsing. Runs before pydantic so hostile input never reaches it."""

from __future__ import annotations

import json
import math
from typing import Any, NoReturn

from pydantic import BaseModel, ValidationError
from starlette.requests import Request

from veto.api.errors import ApiError

MAX_BODY_BYTES = 1_048_576
INT_MIN = -(2**63)
INT_MAX = 2**64 - 1
MAX_DEPTH = 64  # objects and arrays, counting the body itself


def _bad(message: str) -> ApiError:
    return ApiError(400, "invalid_request", message)


def _refuse_constant(name: str) -> NoReturn:
    raise _bad(f"{name} is not allowed in JSON numbers")


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Refuse repeated keys: a proxy reading the first `tool` and Veto reading the last
    would see different calls."""
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _bad(f"duplicate key {key!r} in JSON object")
        out[key] = value
    return out


async def read_json_object(request: Request, *, limit: int = MAX_BODY_BYTES) -> dict[str, Any]:
    """Read the body as a JSON object. Raises ApiError (400 or 413) on anything else."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise ApiError(413, "payload_too_large", f"request body exceeds {limit} bytes")
        chunks.append(chunk)
    try:
        data = json.loads(
            b"".join(chunks), parse_constant=_refuse_constant, object_pairs_hook=_unique_keys
        )
    except ApiError:
        raise
    except RecursionError:
        raise _bad("JSON nested too deeply") from None
    except ValueError as exc:  # JSONDecodeError, bad UTF-8, int literal too long
        raise _bad(f"malformed JSON: {exc}") from None
    if not isinstance(data, dict):
        raise _bad("request body must be a JSON object")
    _check_values(data)
    return data


def _check_values(root: dict[str, Any]) -> None:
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
                raise _bad(f"integer out of range at {where}")
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise _bad(f"number out of range at {where}")
        elif isinstance(value, str):
            _check_text(value, where)
        elif isinstance(value, dict | list):
            if depth > MAX_DEPTH:
                raise _bad(f"JSON nested deeper than {MAX_DEPTH} levels at {where}")
            if isinstance(value, dict):
                for key, item in value.items():
                    _check_text(key, f"{where} (key)")
                    stack.append((item, f"{path}.{key}" if path else key, depth + 1))
            else:
                for i, item in enumerate(value):
                    stack.append((item, f"{path}[{i}]", depth + 1))


def _check_text(text: str, where: str) -> None:
    if "\x00" in text:
        raise _bad(f"NUL character in string at {where}")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise _bad(f"invalid unicode (lone surrogate) at {where}") from None


async def parse_body[M: BaseModel](request: Request, model: type[M]) -> M:
    """Read, check and validate a request body. The first validation error becomes a 400."""
    data = await read_json_object(request)
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        err = exc.errors()[0]
        loc = ".".join(str(part) for part in err["loc"])
        raise _bad(f"{loc}: {err['msg']}" if loc else str(err["msg"])) from None
