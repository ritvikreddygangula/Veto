"""Request models and response serializers (spec section 9)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from veto.engine import Violation
from veto.state.base import CallRecord

ID_PATTERN = r"^[A-Za-z0-9_.:-]{1,128}$"


class CheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    run_id: str = Field(pattern=ID_PATTERN)
    tool: str = Field(pattern=ID_PATTERN)
    agent_id: str = Field(default="", max_length=128)
    args: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=128)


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
