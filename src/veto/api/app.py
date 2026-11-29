"""FastAPI application factory for the Veto HTTP API."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from veto.api.errors import install_error_handlers
from veto.api.middleware import BodyLimitMiddleware
from veto.engine import Engine
from veto.state.base import Store, utc_now


def create_app(engine: Engine, store: Store, *, clock: Callable[[], datetime] = utc_now) -> FastAPI:
    """Build the Veto app. Interactive docs are off: the API is unauthenticated."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await store.close()

    app = FastAPI(title="Veto", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    install_error_handlers(app)
    app.add_middleware(BodyLimitMiddleware)

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        try:
            await store.ping()
        except Exception:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ok"})

    return app
