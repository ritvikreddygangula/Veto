"""FastAPI application factory for the Veto HTTP API."""

from __future__ import annotations

from fastapi import FastAPI


def create_app() -> FastAPI:
    """Build the Veto app. Interactive docs are off: the API is unauthenticated."""
    app = FastAPI(title="Veto", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
