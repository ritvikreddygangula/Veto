from collections.abc import AsyncIterator

import httpx
import pytest
from fake_store import FakeStore
from fastapi import FastAPI, Request

from veto.api.app import create_app
from veto.engine import Engine

LIMIT = 1_048_576


@pytest.fixture
async def echo(engine: Engine, store: FakeStore) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(engine, store)

    @app.post("/t/echo")
    async def echo_len(request: Request) -> dict[str, int]:
        return {"n": len(await request.body())}

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


def _assert_413(resp: httpx.Response) -> None:
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "payload_too_large"
    assert set(resp.json()) == {"error"}


async def test_body_at_the_limit_is_accepted(echo: httpx.AsyncClient) -> None:
    resp = await echo.post("/t/echo", content=b"x" * LIMIT)
    assert resp.status_code == 200
    assert resp.json() == {"n": LIMIT}


async def test_body_over_limit_by_content_length_is_413(echo: httpx.AsyncClient) -> None:
    resp = await echo.post("/t/echo", content=b"x" * (LIMIT + 1))
    _assert_413(resp)


async def test_content_length_over_limit_is_refused_without_reading_body(
    engine: Engine, store: FakeStore
) -> None:
    app: FastAPI = create_app(engine, store)
    sent: list[dict[str, object]] = []
    received = 0

    async def receive() -> dict[str, object]:
        nonlocal received
        received += 1
        return {"type": "http.request", "body": b"x", "more_body": False}

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/check",
        "raw_path": b"/v1/check",
        "query_string": b"",
        "headers": [(b"content-length", str(LIMIT + 1).encode())],
        "client": ("t", 1),
        "server": ("t", 80),
        "scheme": "http",
        "http_version": "1.1",
        "root_path": "",
    }
    await app(scope, receive, send)  # type: ignore[arg-type]
    assert sent[0]["status"] == 413
    assert received == 0


async def test_streamed_body_over_limit_without_content_length_is_413(
    echo: httpx.AsyncClient,
) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(LIMIT // 65_536 + 2):
            yield b"x" * 65_536

    request = echo.build_request("POST", "/t/echo", content=chunks())
    assert "content-length" not in request.headers
    _assert_413(await echo.send(request))


async def test_server_keeps_answering_after_413(echo: httpx.AsyncClient) -> None:
    _assert_413(await echo.post("/t/echo", content=b"x" * (LIMIT + 1)))
    assert (await echo.get("/healthz")).status_code == 200


async def test_liar_content_length_cannot_smuggle_more_bytes(echo: httpx.AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(LIMIT // 65_536 + 2):
            yield b"x" * 65_536

    request = echo.build_request(
        "POST", "/t/echo", content=chunks(), headers={"content-length": "100"}
    )
    _assert_413(await echo.send(request))
