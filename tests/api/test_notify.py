"""The approval webhook: sent after the check returns, never able to break a check."""

import asyncio
import logging
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.api.notify import WebhookNotifier, approval_message, parse_http_url
from veto.engine import Engine, Violation
from veto.state.base import CallRecord, utc_now
from veto.state.memory import MemoryStore

HOOK = "https://hooks.example.com/services/T000/SECRET-PATH?token=SECRET-QUERY"


def _record() -> CallRecord:
    return CallRecord(
        call_id="call_1",
        run_id="r1",
        seq=2,
        tool="issue_refund",
        args={"order_id": "A-1001", "amount": 250},
        decision="require_approval",
        violations=[
            Violation("p1", "require_approval", "Refund above 100.0 requires approval.", False)
        ],
        policy_version="sha256:x",
        status="pending_approval",
        result={},
        idempotency_key=None,
        latency_us=5,
        created_at=utc_now(),
        reported_at=None,
    )


def test_message_has_the_tool_args_reasons_and_endpoint() -> None:
    msg = approval_message(_record(), "https://veto.example.com/")
    assert msg == {
        "event": "approval_requested",
        "call_id": "call_1",
        "run_id": "r1",
        "tool": "issue_refund",
        "args": {"order_id": "A-1001", "amount": 250},
        "reasons": ["Refund above 100.0 requires approval."],
        "approve_endpoint": "https://veto.example.com/v1/calls/call_1/approve",
    }


def test_message_omits_the_endpoint_without_a_public_url() -> None:
    assert "approve_endpoint" not in approval_message(_record(), None)


@pytest.mark.parametrize("bad", ["", "ftp://x.com/h", "x.com/h", "http://", "javascript:alert(1)"])
def test_only_http_urls_are_accepted(bad: str) -> None:
    with pytest.raises(ValueError, match="http"):
        parse_http_url(bad, "VETO_APPROVAL_WEBHOOK")


def test_a_good_url_is_returned_unchanged() -> None:
    assert parse_http_url(HOOK, "X") == HOOK


class Recorder:
    def __init__(self) -> None:
        self.records: list[CallRecord] = []

    async def __call__(self, rec: CallRecord) -> None:
        self.records.append(rec)


def _app(engine: Engine, notifier: Any) -> Any:
    return create_app(engine, MemoryStore(), notifier=notifier)


def _client(app: Any, raise_app_exceptions: bool = True) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
    return httpx.AsyncClient(transport=transport, base_url="http://t")


def _refund(run: str, amount: float, **extra: Any) -> dict[str, Any]:
    return {
        "run_id": run,
        "tool": "issue_refund",
        "args": {"order_id": "A-1", "amount": amount},
        **extra,
    }


async def _lookup(c: httpx.AsyncClient, run: str) -> None:
    look = await c.post(
        "/v1/check", json={"run_id": run, "tool": "lookup_order", "args": {"order_id": "A-1"}}
    )
    done = {"status": "succeeded", "result": {"order_id": "A-1"}}
    await c.post(f"/v1/calls/{look.json()['call_id']}/result", json=done)


async def test_notifies_once_for_each_new_pending_call(engine: Engine) -> None:
    rec = Recorder()
    async with _client(_app(engine, rec)) as c:
        await _lookup(c, "r")  # allowed
        await c.post("/v1/check", json=_refund("blocked", 250))  # blocked: no lookup
        held = (await c.post("/v1/check", json=_refund("r", 250, idempotency_key="k1"))).json()
        assert held["decision"] == "require_approval"
        again = (await c.post("/v1/check", json=_refund("r", 250, idempotency_key="k1"))).json()
        assert again["call_id"] == held["call_id"]
    assert [r.call_id for r in rec.records] == [held["call_id"]]
    assert rec.records[0].tool == "issue_refund"


async def test_the_response_is_sent_before_the_notifier_finishes(engine: Engine) -> None:
    order: list[str] = []
    release = asyncio.Event()

    async def slow(rec: CallRecord) -> None:
        await release.wait()
        order.append("notified")

    app = _app(engine, slow)
    async with _client(app) as c:
        await _lookup(c, "r")

    async def run_request(body: bytes) -> None:
        sent = False

        async def receive() -> dict[str, Any]:
            nonlocal sent
            if sent:
                await asyncio.sleep(3600)
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.body" and not message.get("more_body"):
                order.append("responded")
                release.set()

        scope = {
            "type": "http",
            "method": "POST",
            "path": "/v1/check",
            "raw_path": b"/v1/check",
            "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
            "http_version": "1.1",
            "scheme": "http",
            "server": ("t", 80),
            "client": ("c", 1),
            "root_path": "",
        }
        await app(scope, receive, send)

    import json

    async with app.router.lifespan_context(app):
        await asyncio.wait_for(run_request(json.dumps(_refund("r", 250)).encode()), 5)
    assert order == ["responded", "notified"]


async def test_a_notifier_that_raises_does_not_break_the_check(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    async def boom(rec: CallRecord) -> None:
        raise RuntimeError("hook exploded")

    caplog.set_level(logging.WARNING)
    async with _client(_app(engine, boom)) as c:  # raise_app_exceptions stays True
        await _lookup(c, "r")
        resp = await c.post("/v1/check", json=_refund("r", 250))
    assert resp.status_code == 200 and resp.json()["decision"] == "require_approval"
    assert any("approval notification" in r.getMessage() for r in caplog.records)


async def _send(transport: httpx.AsyncBaseTransport, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    async with httpx.AsyncClient(transport=transport) as client:
        await WebhookNotifier(HOOK, public_url=None, client=client)(_record())


async def test_the_webhook_gets_the_json_message() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await WebhookNotifier(HOOK, public_url=None, client=client)(_record())
    (req,) = seen
    assert req.method == "POST" and str(req.url) == HOOK
    assert req.headers["content-type"] == "application/json"
    assert b'"event":"approval_requested"' in req.content.replace(b" ", b"")


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(500),
        lambda r: (_ for _ in ()).throw(httpx.ConnectError("refused")),
        lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("slow")),
    ],
    ids=["500", "connect-error", "timeout"],
)
async def test_a_failing_webhook_is_logged_without_its_secret_url(
    handler: Any, caplog: pytest.LogCaptureFixture
) -> None:
    await _send(httpx.MockTransport(handler), caplog)
    messages = " ".join(r.getMessage() for r in caplog.records)
    assert "hooks.example.com" in messages
    assert "SECRET-PATH" not in messages and "SECRET-QUERY" not in messages


async def test_an_automatic_event_is_posted_as_json() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await WebhookNotifier(HOOK, client=client).event({"event": "auto_activated", "tool": "t"})
    (req,) = seen
    assert req.method == "POST" and str(req.url) == HOOK
    assert req.content.replace(b" ", b"") == b'{"event":"auto_activated","tool":"t"}'


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(500),
        lambda r: (_ for _ in ()).throw(httpx.ConnectError("refused")),
    ],
    ids=["500", "connect-error"],
)
async def test_a_failing_event_is_logged_without_its_secret_url(
    handler: Any, caplog: pytest.LogCaptureFixture
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with caplog.at_level(logging.WARNING, logger="veto.notify"):
            await WebhookNotifier(HOOK, client=client).event({"event": "auto_rolled_back"})
    messages = " ".join(r.getMessage() for r in caplog.records)
    assert "hooks.example.com" in messages and "SECRET" not in messages
