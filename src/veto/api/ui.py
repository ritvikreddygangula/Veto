"""Serve the dashboard: static files from the package, under a strict content security policy.

The files carry no data and need no token. Every number on the page comes from the admin API
with the token the person types in (D-057).
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, RedirectResponse, Response

UI_DIR = Path(__file__).resolve().parent.parent / "ui"

CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".woff2": "font/woff2",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


def _find(relative: str) -> Path | None:
    """A known file inside the UI folder, or None. Never leaves the folder."""
    if not relative or relative.startswith("/") or "\\" in relative:
        return None
    parts = relative.split("/")
    if any(p in ("", ".", "..") or p.startswith(".") for p in parts):
        return None
    candidate = (UI_DIR / relative).resolve()
    try:
        candidate.relative_to(UI_DIR.resolve())
    except ValueError:
        return None
    if candidate.suffix not in TYPES or not candidate.is_file():
        return None
    return candidate


def _send(path: Path) -> Response:
    return FileResponse(path, media_type=TYPES[path.suffix], headers=HEADERS)


def register_ui(app: FastAPI) -> None:
    @app.get("/ui", include_in_schema=False)
    async def ui_index() -> Response:
        index = _find("index.html")
        return _send(index) if index else Response(status_code=404)

    @app.get("/ui/{path:path}", include_in_schema=False)
    async def ui_file(path: str) -> Response:
        found = _find(path)
        return _send(found) if found else Response(status_code=404)

    @app.get("/", include_in_schema=False)
    async def root() -> Response:
        return RedirectResponse("/ui", status_code=307)
