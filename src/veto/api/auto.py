"""Routes for the mode and limits of each tool, the activation records and an on-demand pass
(D-051 to D-054). All admin only."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse

from veto.api.body import parse_body
from veto.api.errors import ApiError, store_errors
from veto.api.models import (
    AutoRunRequest,
    AutoSettingRequest,
    auto_activation_json,
    auto_setting_json,
)
from veto.auto.limits import AutoLimits
from veto.auto.promoter import AutoPromoter
from veto.jsonsafe import ID_PATTERN
from veto.state.base import AutoSetting, Store, utc_now


def install_auto_routes(
    app: FastAPI,
    store: Store,
    admin: Sequence[Any],
    promoter: AutoPromoter,
    clock: Callable[[], datetime] = utc_now,
) -> None:
    @app.get("/v1/auto", dependencies=admin)
    async def list_settings() -> JSONResponse:
        with store_errors():
            rows = await store.list_auto_settings()
        return JSONResponse({"tools": [auto_setting_json(r.tool, r) for r in rows]})

    # Fixed paths first, so `activations` and `run` are never read as a tool name.
    @app.get("/v1/auto/activations", dependencies=admin)
    async def list_activations(
        tool: str | None = Query(None, max_length=200),
        status: str | None = Query(None, pattern="^(watching|confirmed|rolled_back|superseded)$"),
        limit: int = Query(100, ge=1, le=500),
    ) -> JSONResponse:
        with store_errors():
            rows = await store.list_auto_activations(tool, status, limit)
        return JSONResponse({"activations": [auto_activation_json(a) for a in rows]})

    @app.post("/v1/auto/run", dependencies=admin)
    async def run(request: Request) -> JSONResponse:
        body = await parse_body(request, AutoRunRequest)
        outcomes = await promoter.run(act=not body.dry_run)
        request.state.log_fields = {"dry_run": body.dry_run, "outcomes": len(outcomes)}
        return JSONResponse(
            {
                "outcomes": [
                    {"kind": o.kind, "tool": o.tool, "detail": o.detail, "ref": o.ref}
                    for o in outcomes
                ]
            }
        )

    @app.get("/v1/auto/{tool}", dependencies=admin)
    async def show(tool: str) -> JSONResponse:
        with store_errors():
            row = await store.get_auto_setting(tool)
        return JSONResponse(auto_setting_json(tool, row))

    @app.put("/v1/auto/{tool}", dependencies=admin)
    async def put(tool: str, request: Request) -> JSONResponse:
        body = await parse_body(request, AutoSettingRequest)
        if not re.fullmatch(ID_PATTERN, tool):
            raise ApiError(400, "invalid_request", "tool: not a plain tool name")
        limits: dict[str, Any] = {}
        if body.limits or body.mode == "bounded":
            try:
                parsed = AutoLimits.parse(body.limits)
            except ValueError as exc:
                raise ApiError(400, "invalid_request", f"limits: {exc}") from None
            if body.mode == "bounded" and not parsed.equals and not parsed.ceilings:
                raise ApiError(
                    400,
                    "invalid_request",
                    "limits: bounded needs at least one of equals or ceilings",
                )
            limits = parsed.to_json()
        with store_errors():
            row = await store.set_auto_setting(
                AutoSetting(tool, body.mode, limits, body.actor, clock())
            )
        request.state.log_fields = {"tool": tool, "mode": body.mode, "author": body.actor}
        return JSONResponse(auto_setting_json(tool, row))
