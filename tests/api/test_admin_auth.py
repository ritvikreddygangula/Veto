import logging

import httpx
import pytest
from fastapi import Depends, FastAPI

from veto.api.admin import make_admin_guard
from veto.api.errors import install_error_handlers
from veto.api.middleware import AccessLogMiddleware

TOKEN = "s3cret-token-value"


def _app(token: str | None) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.add_middleware(AccessLogMiddleware)

    @app.get("/admin", dependencies=[Depends(make_admin_guard(token))])
    async def admin() -> dict[str, bool]:
        return {"ok": True}

    return app


async def _get(token: str | None, headers: dict[str, str | bytes]) -> httpx.Response:
    transport = httpx.ASGITransport(app=_app(token), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        return await c.get("/admin", headers=headers)


@pytest.mark.parametrize("token", [None, ""])
async def test_without_a_configured_token_admin_is_disabled(token: str | None) -> None:
    resp = await _get(token, {"Authorization": f"Bearer {TOKEN}"})
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "admin_disabled"
    assert "VETO_ADMIN_TOKEN" in resp.json()["error"]["message"]


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "Bearer",
        "Bearer ",
        "Basic " + TOKEN,
        "bearer " + TOKEN,
        "Bearer wrong",
        "Bearer  " + TOKEN,
        "Bearer " + TOKEN + " extra",
        TOKEN,
        "Bearer " + TOKEN[:-1],
        "Bearer " + TOKEN + "x",
    ],
)
async def test_missing_or_wrong_credentials_are_401(header: str | None) -> None:
    headers: dict[str, str | bytes] = {} if header is None else {"Authorization": header}
    resp = await _get(TOKEN, headers)
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "unauthorized"
    assert resp.headers["www-authenticate"] == "Bearer"
    assert TOKEN not in resp.text


async def test_the_right_token_passes() -> None:
    resp = await _get(TOKEN, {"Authorization": f"Bearer {TOKEN}"})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


async def test_non_ascii_credentials_are_401_not_a_crash() -> None:
    resp = await _get(TOKEN, {"Authorization": b"Bearer \xfc\xf1\xff"})
    assert resp.status_code == 401


async def test_the_token_never_reaches_the_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    await _get(TOKEN, {"Authorization": f"Bearer {TOKEN}"})
    await _get(TOKEN, {"Authorization": f"Bearer {TOKEN}nope"})
    assert TOKEN not in caplog.text
    assert not any(TOKEN in str(v) for r in caplog.records for v in vars(r).values())


@pytest.mark.parametrize("token", [None, TOKEN])
async def test_agent_routes_stay_open(engine, store, token: str | None) -> None:  # type: ignore[no-untyped-def]
    from veto.api.app import create_app

    app = create_app(engine, store, admin_token=token)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        check = await c.post("/v1/check", json={"run_id": "r1", "tool": "lookup_order"})
        assert check.status_code == 200
        assert (await c.get("/healthz")).status_code == 200
        assert (await c.get("/v1/runs/r1")).status_code == 200
        assert (await c.get("/v1/policies")).status_code == 200
