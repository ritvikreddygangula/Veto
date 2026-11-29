"""Strict request body parsing. Runs before pydantic so hostile input never reaches it."""

from __future__ import annotations

import json
from typing import Any, NoReturn

from pydantic import BaseModel, ValidationError
from starlette.requests import Request

from veto.api.errors import ApiError

MAX_BODY_BYTES = 1_048_576
INT_MIN = -(2**63)
INT_MAX = 2**64 - 1


def _bad(message: str) -> ApiError:
    return ApiError(400, "invalid_request", message)


def _refuse_constant(name: str) -> NoReturn:
    raise _bad(f"{name} is not allowed in JSON numbers")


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
        data = json.loads(b"".join(chunks), parse_constant=_refuse_constant)
    except ApiError:
        raise
    except RecursionError:
        raise _bad("JSON nested too deeply") from None
    except ValueError as exc:  # JSONDecodeError, bad UTF-8, int literal too long
        raise _bad(f"malformed JSON: {exc}") from None
    if not isinstance(data, dict):
        raise _bad("request body must be a JSON object")
    _check_int_ranges(data)
    return data


def _check_int_ranges(root: dict[str, Any]) -> None:
    """Refuse ints outside [-2**63, 2**64-1]. Iterative: parsed depth can be large."""
    stack: list[tuple[Any, str]] = [(root, "")]
    while stack:
        value, path = stack.pop()
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            if not INT_MIN <= value <= INT_MAX:
                raise _bad(f"integer out of range at {path}")
        elif isinstance(value, dict):
            for key, item in value.items():
                stack.append((item, f"{path}.{key}" if path else str(key)))
        elif isinstance(value, list):
            for i, item in enumerate(value):
                stack.append((item, f"{path}[{i}]"))


async def parse_body[M: BaseModel](request: Request, model: type[M]) -> M:
    """Read, check and validate a request body. The first validation error becomes a 400."""
    data = await read_json_object(request)
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        err = exc.errors()[0]
        loc = ".".join(str(part) for part in err["loc"])
        raise _bad(f"{loc}: {err['msg']}" if loc else str(err["msg"])) from None
