import httpx
from fake_store import FakeStore

from veto.api.app import create_app
from veto.engine import Engine


async def test_healthz_ok(client: httpx.AsyncClient) -> None:
    resp = await client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "mode": "enforce"}


async def test_healthz_503_when_store_ping_fails(
    client: httpx.AsyncClient, store: FakeStore
) -> None:
    store.ping_error = RuntimeError("db down")
    resp = await client.get("/healthz")
    assert resp.status_code == 503
    assert resp.json() == {"status": "unavailable"}


async def test_docs_routes_disabled(client: httpx.AsyncClient) -> None:
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert (await client.get(path)).status_code == 404, path


async def test_store_is_closed_on_shutdown(engine: Engine, store: FakeStore) -> None:
    app = create_app(engine, store)
    async with app.router.lifespan_context(app):
        assert not store.closed
    assert store.closed


async def test_store_is_opened_before_serving(engine: Engine, store: FakeStore) -> None:
    app = create_app(engine, store)
    assert not store.opened
    async with app.router.lifespan_context(app):
        assert store.opened
