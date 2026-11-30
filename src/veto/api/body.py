"""Strict request body parsing. Runs before pydantic so hostile input never reaches it."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ValidationError
from starlette.requests import Request

from veto.api.errors import ApiError
from veto.jsonsafe import MAX_BYTES, UnsafeJsonError, loads_strict

MAX_BODY_BYTES = MAX_BYTES


def _bad(message: str) -> ApiError:
    return ApiError(400, "invalid_request", message)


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
        data = loads_strict(b"".join(chunks))
    except UnsafeJsonError as exc:
        raise _bad(str(exc)) from None
    except ValueError as exc:  # JSONDecodeError, bad UTF-8, int literal too long
        raise _bad(f"malformed JSON: {exc}") from None
    if not isinstance(data, dict):
        raise _bad("request body must be a JSON object")
    return data


async def parse_body[M: BaseModel](request: Request, model: type[M]) -> M:
    """Read, check and validate a request body. The first validation error becomes a 400."""
    data = await read_json_object(request)
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        err = exc.errors()[0]
        loc = ".".join(str(part) for part in err["loc"])
        raise _bad(f"{loc}: {err['msg']}" if loc else str(err["msg"])) from None
