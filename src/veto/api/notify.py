"""Tell a person that a call is waiting for approval (an optional webhook).

It runs after /v1/check has answered, so it can never slow or fail a check.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from veto.state.base import CallRecord

log = logging.getLogger("veto.notify")

Notifier = Callable[[CallRecord], Awaitable[None]]


def parse_http_url(url: str, name: str) -> str:
    """Return url if it is an http(s) URL with a host; otherwise raise ValueError naming it."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{name} must be an http or https URL, got {url!r}")
    return url


def approval_message(rec: CallRecord, public_url: str | None) -> dict[str, Any]:
    """The JSON sent for a new pending call. The args are included: send it only to places
    that may see them. The endpoint is where an admin POSTs; it cannot approve by itself."""
    message: dict[str, Any] = {
        "event": "approval_requested",
        "call_id": rec.call_id,
        "run_id": rec.run_id,
        "tool": rec.tool,
        "args": rec.args,
        "reasons": [v.message for v in rec.violations],
    }
    if public_url:
        message["approve_endpoint"] = f"{public_url.rstrip('/')}/v1/calls/{rec.call_id}/approve"
    return message


class WebhookNotifier:
    """POST approval_message to a URL. Failures are logged and never raised."""

    def __init__(
        self,
        url: str,
        *,
        public_url: str | None = None,
        client: httpx.AsyncClient | None = None,
        timeout: float = 2.0,
    ) -> None:
        self._url = url
        self._public_url = public_url
        self._client = client
        self._owns_client = client is None
        self._timeout = timeout
        # Webhook URLs often carry a secret in the path or query, so only the host is logged.
        self._where = urlsplit(url).hostname

    async def __call__(self, rec: CallRecord) -> None:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout)
        try:
            resp = await self._client.post(self._url, json=approval_message(rec, self._public_url))
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            log.warning("approval webhook to %s answered %s", self._where, exc.response.status_code)
        except Exception as exc:
            log.warning("approval webhook to %s failed: %s", self._where, type(exc).__name__)

    async def event(self, message: dict[str, Any]) -> None:
        """POST any event message (an automatic activation or rollback). Never raises."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self._timeout)
        try:
            resp = await self._client.post(self._url, json=message)
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            log.warning("event webhook to %s answered %s", self._where, exc.response.status_code)
        except Exception as exc:
            log.warning("event webhook to %s failed: %s", self._where, type(exc).__name__)

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()


def safely(notifier: Notifier) -> Notifier:
    """Wrap a notifier so an exception is logged, not raised after the response."""

    async def run(rec: CallRecord) -> None:
        try:
            await notifier(rec)
        except Exception as exc:
            log.warning("approval notification failed: %s", type(exc).__name__)

    return run
