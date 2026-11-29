"""Request models and response serializers (spec section 9)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from veto.engine import Violation
from veto.policy import Policy
from veto.state.base import CallRecord, RunView

ID_PATTERN = r"^[A-Za-z0-9_.:-]{1,128}$"


class CheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    run_id: str = Field(pattern=ID_PATTERN)
    tool: str = Field(pattern=ID_PATTERN)
    agent_id: str = Field(default="", max_length=128)
    args: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=128)


class ResultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: Literal["succeeded", "failed"]
    result: dict[str, Any] = Field(default_factory=dict)


def rfc3339(value: datetime) -> str:
    """RFC 3339 in UTC with a Z suffix. Naive values are taken as UTC."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def violation_json(v: Violation) -> dict[str, Any]:
    return {"policy_id": v.policy_id, "effect": v.effect, "message": v.message, "error": v.error}


def check_json(rec: CallRecord) -> dict[str, Any]:
    return {
        "call_id": rec.call_id,
        "run_id": rec.run_id,
        "seq": rec.seq,
        "decision": rec.decision,
        "violations": [violation_json(v) for v in rec.violations],
        "policy_version": rec.policy_version,
        "latency_us": rec.latency_us,
    }


def call_json(rec: CallRecord) -> dict[str, Any]:
    return {
        "call_id": rec.call_id,
        "seq": rec.seq,
        "tool": rec.tool,
        "args": rec.args,
        "decision": rec.decision,
        "violations": [violation_json(v) for v in rec.violations],
        "status": rec.status,
        "result": rec.result,
        "created_at": rfc3339(rec.created_at),
        "reported_at": rfc3339(rec.reported_at) if rec.reported_at else None,
        "latency_us": rec.latency_us,
    }


def run_json(view: RunView) -> dict[str, Any]:
    return {
        "run_id": view.run_id,
        "agent_id": view.agent_id,
        "started_at": rfc3339(view.started_at),
        "calls": [call_json(c) for c in sorted(view.calls, key=lambda c: c.seq)],
    }


def policies_json(version: str, policies: Sequence[Policy]) -> dict[str, Any]:
    return {
        "version": version,
        "policies": [
            {
                "id": p.id,
                "description": p.description,
                "tools": list(p.tools),
                "effect": p.effect,
                "violation": p.violation,
                "message": p.message,
            }
            for p in policies
        ],
    }
