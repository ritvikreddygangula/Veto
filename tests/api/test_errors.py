import httpx
import pytest
from fake_store import FakeStore
from fastapi import FastAPI, HTTPException

from veto.api.app import create_app
from veto.api.errors import ApiError
from veto.engine import Engine


def _error(resp: httpx.Response, status: int, code: str) -> str:
    assert resp.status_code == status
    body = resp.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == code
    return str(body["error"]["message"])


def _client(app: FastAPI) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://t")


@pytest.fixture
def app(engine: Engine, store: FakeStore) -> FastAPI:
    app = create_app(engine, store)

    @app.get("/t/api-error")
    async def api_error() -> None:
        raise ApiError(409, "conflict", "nope")

    @app.get("/t/boom")
    async def boom() -> None:
        raise RuntimeError("secret internals")

    @app.get("/t/query")
    async def query(n: int) -> int:
        return n

    @app.get("/t/teapot")
    async def teapot() -> None:
        raise HTTPException(status_code=418, detail="short and stout")

    return app


async def test_unknown_route_404_in_error_format(client: httpx.AsyncClient) -> None:
    _error(await client.get("/nope"), 404, "not_found")


async def test_wrong_method_405_in_error_format(client: httpx.AsyncClient) -> None:
    resp = await client.post("/healthz")
    _error(resp, 405, "method_not_allowed")
    assert "GET" in resp.headers["allow"]


async def test_api_error_uses_its_status_code_and_message(app: FastAPI) -> None:
    async with _client(app) as c:
        assert _error(await c.get("/t/api-error"), 409, "conflict") == "nope"


async def test_fastapi_validation_error_is_400_not_422(app: FastAPI) -> None:
    async with _client(app) as c:
        message = _error(await c.get("/t/query", params={"n": "abc"}), 400, "invalid_request")
    assert message.startswith("n: ")


async def test_internal_error_is_500_without_traceback(
    app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    async with _client(app) as c:
        resp = await c.get("/t/boom")
    assert _error(resp, 500, "internal") == "internal server error"
    assert "secret internals" not in resp.text
    assert "Traceback" not in resp.text
    record = next(r for r in caplog.records if r.levelname == "ERROR")
    assert record.exc_info is not None


async def test_unmapped_http_exception_is_still_in_error_format(app: FastAPI) -> None:
    async with _client(app) as c:
        _error(await c.get("/t/teapot"), 418, "invalid_request")
