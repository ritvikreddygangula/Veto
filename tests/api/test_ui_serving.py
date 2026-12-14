"""The dashboard is static files served at /ui with a strict content security policy."""

from collections.abc import AsyncIterator

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.state.memory import MemoryStore

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


@pytest.fixture
async def c(engine: Engine) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(engine, MemoryStore(), admin_token="admin", mode="observe")
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        yield client


async def test_ui_serves_index_with_the_csp(c: httpx.AsyncClient) -> None:
    resp = await c.get("/ui")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert resp.headers["content-security-policy"] == CSP
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert resp.headers["cache-control"] == "no-cache"
    assert "<title>" in resp.text


async def test_ui_needs_no_token_and_carries_no_data(c: httpx.AsyncClient) -> None:
    resp = await c.get("/ui")
    assert resp.status_code == 200
    assert "admin" not in resp.text.lower().replace("administrator", "")  # no token baked in


@pytest.mark.parametrize(
    "path",
    [
        "/ui/../app.py",
        "/ui/%2e%2e/app.py",
        "/ui/..%2fapp.py",
        "/ui/views/../../cli.py",
        "/ui//etc/passwd",
    ],
)
async def test_ui_blocks_path_traversal(c: httpx.AsyncClient, path: str) -> None:
    resp = await c.get(path)
    assert resp.status_code == 404
    assert "import" not in resp.text


async def test_ui_serves_only_known_types_with_the_right_content_type(
    c: httpx.AsyncClient,
) -> None:
    css = await c.get("/ui/app.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    js = await c.get("/ui/app.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"]
    assert js.headers["content-security-policy"] == CSP
    assert (await c.get("/ui/DESIGN.md")).status_code == 404  # notes are not served
    assert (await c.get("/ui/views")).status_code == 404  # no directory listing
    assert (await c.get("/ui/nothing.js")).status_code == 404


async def test_root_redirects_to_ui(c: httpx.AsyncClient) -> None:
    resp = await c.get("/", follow_redirects=False)
    assert resp.status_code == 307
    assert resp.headers["location"] == "/ui"


async def test_healthz_names_the_mode(c: httpx.AsyncClient) -> None:
    assert (await c.get("/healthz")).json() == {"status": "ok", "mode": "observe"}
