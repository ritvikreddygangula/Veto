"""The bearer token that protects admin endpoints (D-027)."""

from __future__ import annotations

import hmac
from collections.abc import Callable

from fastapi import Request

from veto.api.errors import ApiError

_PREFIX = "Bearer "


def make_admin_guard(token: str | None) -> Callable[[Request], None]:
    """A dependency that lets a request through only with `Authorization: Bearer <token>`.

    With no token configured every admin endpoint is 503, never open. The check compares
    bytes in constant time and says the same thing for a missing and a wrong credential.
    """
    expected = token.encode() if token else None

    def require_admin(request: Request) -> None:
        if expected is None:
            raise ApiError(
                503,
                "admin_disabled",
                "admin endpoints are off: set VETO_ADMIN_TOKEN to enable them",
            )
        header = request.headers.get("authorization", "")
        given = header[len(_PREFIX) :] if header.startswith(_PREFIX) else ""
        if not hmac.compare_digest(given.encode(), expected):
            raise ApiError(
                401, "unauthorized", "missing or wrong admin token", {"WWW-Authenticate": "Bearer"}
            )

    return require_admin
