"""The token that lets a backend send trusted context with a check (D-041)."""

from __future__ import annotations

import hmac
from collections.abc import Callable

from fastapi import Request

from veto.api.errors import ApiError

CONTEXT_HEADER = "x-veto-context-token"


def make_context_guard(token: str | None) -> Callable[[Request], None]:
    """A check that lets a request carry `context` only with the right context token.

    Refused with 400, never ignored: a dropped fact would turn "verified" into "unknown"
    without the sender knowing. A missing and a wrong token get the same answer, and the
    comparison takes the same time either way.
    """
    expected = token.encode() if token else None

    def require_context_token(request: Request) -> None:
        if expected is None:
            raise ApiError(
                400,
                "untrusted_context",
                "this server does not accept context: set VETO_CONTEXT_TOKEN to enable it",
            )
        given = request.headers.get(CONTEXT_HEADER, "")
        if not hmac.compare_digest(given.encode(), expected):
            raise ApiError(
                400,
                "untrusted_context",
                "context is only accepted with the right X-Veto-Context-Token header",
            )

    return require_context_token
