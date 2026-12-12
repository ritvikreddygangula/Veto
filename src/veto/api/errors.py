"""API errors. Every non-2xx response uses {"error": {"code": ..., "message": ...}}."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from veto.state.base import ConflictError, NotFoundError

log = logging.getLogger("veto.api")

_CODE_FOR_STATUS = {
    400: "invalid_request",
    401: "unauthorized",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    503: "unavailable",
}
_LOC_PREFIXES = frozenset({"body", "query", "path", "header", "cookie"})


class ApiError(Exception):
    def __init__(
        self, status: int, code: str, message: str, headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers


def from_store_error(exc: Exception) -> ApiError | None:
    """Map a store failure the client caused. None means it is not the client's doing."""
    if isinstance(exc, NotFoundError):
        return ApiError(404, "not_found", str(exc))
    if isinstance(exc, ConflictError):
        return ApiError(409, "conflict", str(exc))
    return None


@contextmanager
def store_errors() -> Iterator[None]:
    """Turn NotFoundError and ConflictError from the store into API errors."""
    try:
        yield
    except Exception as exc:
        api_error = from_store_error(exc)
        if api_error is None:
            raise
        raise api_error from exc


def error_body(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


def error_response(
    status: int, code: str, message: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(error_body(code, message), status_code=status, headers=headers)


def _api_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)
    return error_response(exc.status, exc.code, exc.message, exc.headers)


def _http_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    if exc.status_code >= 500:
        code = "internal"
    else:
        code = _CODE_FOR_STATUS.get(exc.status_code, "invalid_request")
    headers = dict(exc.headers) if exc.headers else None
    return error_response(exc.status_code, code, str(exc.detail), headers)


def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    """FastAPI's own validation (query, path). Bodies are parsed by hand, so never 422."""
    assert isinstance(exc, RequestValidationError)
    err = exc.errors()[0]
    loc = [str(p) for p in err["loc"]]
    if loc and loc[0] in _LOC_PREFIXES:
        loc = loc[1:]
    prefix = ".".join(loc)
    message = f"{prefix}: {err['msg']}" if prefix else str(err["msg"])
    return error_response(400, "invalid_request", message)


def _internal_error(_: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled error", exc_info=exc)
    return error_response(500, "internal", "internal server error")


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _internal_error)
