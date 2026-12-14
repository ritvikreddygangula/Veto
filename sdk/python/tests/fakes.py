"""A scripted fake Veto server on httpx.MockTransport. No network, no server package."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

Responder = Callable[[httpx.Request], httpx.Response]


def decision_body(
    decision: str = "allow",
    *,
    call_id: str = "call_1",
    violations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "call_id": call_id,
        "run_id": "run_1",
        "seq": 1,
        "decision": decision,
        "violations": violations or [],
        "policy_version": "sha256:abc",
        "latency_us": 12,
    }


def violation(
    policy_id: str = "p1",
    message: str = "nope",
    effect: str = "block",
    fix: dict[str, str] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "policy_id": policy_id,
        "effect": effect,
        "message": message,
        "error": False,
    }
    if fix is not None:
        out["fix"] = fix
    return out


@dataclass
class FakeServer:
    """Answers checks from `checks` (one per call, the last repeats) and reports from `report`."""

    checks: list[Responder | httpx.Response] = field(default_factory=list)
    report: Responder | httpx.Response = field(default_factory=lambda: httpx.Response(204))
    requests: list[httpx.Request] = field(default_factory=list)
    # Answers to GET /v1/calls/{id}, one per poll; the last one repeats.
    statuses: list[Responder | httpx.Response] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/v1/check":
            step = self.checks.pop(0) if len(self.checks) > 1 else self.checks[0]
        elif request.method == "GET":
            step = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        else:
            step = self.report
        return step(request) if callable(step) else step

    def bodies(self, path: str) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests if r.url.path == path]

    @property
    def check_bodies(self) -> list[dict[str, Any]]:
        return self.bodies("/v1/check")

    @property
    def report_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.path.endswith("/result")]


def respond(decision: str = "allow", **kw: Any) -> httpx.Response:
    return httpx.Response(200, json=decision_body(decision, **kw))


def status_response(
    status: str, reason: str | None = None, *, call_id: str = "call_1"
) -> httpx.Response:
    return httpx.Response(200, json={"call_id": call_id, "status": status, "reason": reason})


def raise_(exc: Exception) -> Responder:
    def responder(request: httpx.Request) -> httpx.Response:
        raise exc

    return responder
