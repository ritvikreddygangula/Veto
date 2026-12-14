"""Request models and response serializers (spec section 9)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from veto.engine import Violation
from veto.feedback import FeedbackRecord
from veto.jsonsafe import ID_PATTERN
from veto.policy import Policy, PolicyError, parse_policies
from veto.state.base import (
    AutoActivation,
    AutoSetting,
    CallRecord,
    PolicyVersion,
    RunView,
    ShadowReport,
    Suggestion,
)


class CheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    run_id: str = Field(pattern=ID_PATTERN)
    tool: str = Field(pattern=ID_PATTERN)
    agent_id: str = Field(default="", max_length=128)
    args: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=128)
    # Facts from the customer's backend. Needs the context token, checked by the route (D-041).
    context: dict[str, Any] = Field(default_factory=dict)


class ResultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: Literal["succeeded", "failed"]
    result: dict[str, Any] = Field(default_factory=dict)


class ApprovalDecisionRequest(BaseModel):
    """An admin's answer on a held call. The reviewer is as typed: one shared token (D-027)."""

    model_config = ConfigDict(extra="forbid", strict=True)

    reviewer: str = Field(min_length=1, max_length=128)
    reason: str = Field(default="", max_length=1000)
    # No default: a bare yes or no is not accepted (D-034).
    scope: Literal["this_call", "category", "suggest"]
    conditions: dict[str, Any] | None = None


class PublishRequest(BaseModel):
    """A new rule set as YAML text, and the version it was written against (D-039)."""

    model_config = ConfigDict(extra="forbid", strict=True)

    policies: str = Field(max_length=1_048_576)
    author: str = Field(min_length=1, max_length=128)
    parent: str = Field(min_length=1, max_length=200)


class ShadowRequest(BaseModel):
    """Load a stored version as the shadow candidate, or clear the slot with `version: null`."""

    model_config = ConfigDict(extra="forbid", strict=True)

    version: str | None = Field(max_length=200)
    actor: str = Field(min_length=1, max_length=128)


class ActivateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    actor: str = Field(min_length=1, max_length=128)
    expected_active: str | None = Field(default=None, max_length=200)


class SuggestionRequest(BaseModel):
    """A suggested rule change from `veto suggestions generate`. The server checks it again."""

    model_config = ConfigDict(extra="forbid", strict=True)

    template: Literal["narrow", "hold"]
    tool: str = Field(min_length=1, max_length=200)
    rule_id: str = Field(min_length=1, max_length=200)
    base_version: str = Field(min_length=1, max_length=200)
    content: str = Field(max_length=1_048_576)
    scope: dict[str, Any]
    reason: str = Field(max_length=2000)
    feedback_ids: list[Annotated[str, Field(max_length=64)]] = Field(max_length=500)
    gates: dict[str, Any]
    author: str = Field(min_length=1, max_length=128)


class SuggestionDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    reviewer: str = Field(min_length=1, max_length=128)
    reason: str = Field(default="", max_length=1000)


class SuggestionActorRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    actor: str = Field(min_length=1, max_length=128)


class AutoSettingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: Literal["manual", "suggest", "bounded"]
    limits: dict[str, Any] = Field(default_factory=dict)
    actor: str = Field(min_length=1, max_length=128)


class AutoRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    dry_run: bool = False


def rfc3339(value: datetime) -> str:
    """RFC 3339 in UTC with a Z suffix. Naive values are taken as UTC."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def violation_json(v: Violation) -> dict[str, Any]:
    out: dict[str, Any] = {
        "policy_id": v.policy_id,
        "effect": v.effect,
        "message": v.message,
        "error": v.error,
    }
    if v.fix:
        out["fix"] = v.fix
    return out


def check_json(rec: CallRecord) -> dict[str, Any]:
    return {
        "call_id": rec.call_id,
        "run_id": rec.run_id,
        "seq": rec.seq,
        "decision": rec.decision,
        "violations": [violation_json(v) for v in rec.violations],
        "policy_version": rec.policy_version,
        "latency_us": rec.latency_us,
        "observed": rec.observed_decision,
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
        "reviewer": rec.reviewer,
        "review_reason": rec.review_reason,
        "reviewed_at": rfc3339(rec.reviewed_at) if rec.reviewed_at else None,
    }


def approval_json(rec: CallRecord) -> dict[str, Any]:
    """A call waiting for a person. Admin only: it carries the call's args."""
    return {
        "call_id": rec.call_id,
        "run_id": rec.run_id,
        "tool": rec.tool,
        "args": rec.args,
        "context": rec.context,
        "violations": [violation_json(v) for v in rec.violations],
        "created_at": rfc3339(rec.created_at),
    }


def feedback_json(row: FeedbackRecord) -> dict[str, Any]:
    """A stored decision. Admin only. Its args were redacted before they were stored."""
    e = row.entry
    return {
        "feedback_id": row.feedback_id,
        "call_id": e.call_id,
        "run_id": e.run_id,
        "agent_id": e.agent_id,
        "tool": e.tool,
        "args": e.args,
        "context": e.context,
        "policy_version": e.policy_version,
        "violations": e.violations,
        "outcome": e.outcome,
        "reviewer": e.reviewer,
        "reason": e.reason,
        "scope": e.scope,
        "conditions": e.conditions.to_json(),
        "learnable": e.learnable,
        "created_at": rfc3339(row.created_at),
    }


def version_json(pv: PolicyVersion, *, content: bool = False) -> dict[str, Any]:
    """A stored rule-set version. Admin only."""
    try:
        rules: int | None = len(parse_policies(pv.content).policies)
    except PolicyError:
        rules = None
    out: dict[str, Any] = {
        "version": pv.version,
        "parent": pv.parent,
        "author": pv.author,
        "created_at": rfc3339(pv.created_at),
        "rules": rules,
    }
    if content:
        out["content"] = pv.content
    return out


def suggestion_json(s: Suggestion, *, stale: bool, content: bool = True) -> dict[str, Any]:
    """A suggested change. Admin only: its reason quotes what reviewers wrote."""
    out: dict[str, Any] = {
        "id": s.id,
        "status": s.status,
        "stale": stale,
        "template": s.template,
        "tool": s.tool,
        "rule_id": s.rule_id,
        "base_version": s.base_version,
        "candidate_version": s.candidate_version,
        "scope": s.scope,
        "reason": s.reason,
        "feedback_ids": s.feedback_ids,
        "gates": s.gates,
        "author": s.author,
        "created_at": rfc3339(s.created_at),
        "decided_by": s.decided_by,
        "decided_at": rfc3339(s.decided_at) if s.decided_at else None,
        "decision_reason": s.decision_reason,
        "accepted_version": s.accepted_version,
    }
    if content:
        out["content"] = s.content
    return out


def shadow_report_json(rep: ShadowReport) -> dict[str, Any]:
    """The disagreement report for one candidate. Admin only: it names calls and tools."""
    return {
        "version": rep.version,
        "checks": rep.checks,
        "disagreements": rep.disagreements,
        "by_rule": rep.by_rule,
        "by_change": rep.by_change,
        "first_at": rfc3339(rep.first_at) if rep.first_at else None,
        "last_at": rfc3339(rep.last_at) if rep.last_at else None,
        "truncated": rep.truncated,
        "unexpected": rep.unexpected,
        "samples": [
            {
                "call_id": s.call_id,
                "run_id": s.run_id,
                "tool": s.tool,
                "active_decision": s.active_decision,
                "candidate_decision": s.candidate_decision,
                "active_rules": s.active_rules,
                "candidate_rules": s.candidate_rules,
                "at": rfc3339(s.at),
            }
            for s in rep.samples
        ],
    }


def call_status_json(rec: CallRecord) -> dict[str, Any]:
    """What an agent may learn about its own call: where it stands, and why if decided."""
    return {"call_id": rec.call_id, "status": rec.status, "reason": rec.review_reason}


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
                "locked": p.locked,
            }
            for p in policies
        ],
    }


def auto_setting_json(tool: str, s: AutoSetting | None) -> dict[str, Any]:
    """A tool's mode and limits. A tool with no stored setting is `manual` (D-051)."""
    if s is None:
        return {
            "tool": tool,
            "mode": "manual",
            "limits": {},
            "updated_by": None,
            "updated_at": None,
        }
    return {
        "tool": s.tool,
        "mode": s.mode,
        "limits": s.limits,
        "updated_by": s.updated_by,
        "updated_at": rfc3339(s.updated_at),
    }


def auto_activation_json(a: AutoActivation) -> dict[str, Any]:
    """An automatic activation: the audit record and its watch state. Admin only."""
    return {
        "id": a.id,
        "tool": a.tool,
        "suggestion_id": a.suggestion_id,
        "version": a.version,
        "previous": a.previous,
        "diff": a.diff,
        "evidence": a.evidence,
        "gates": a.gates,
        "authority": a.authority,
        "activated_at": rfc3339(a.activated_at),
        "watch_until": rfc3339(a.watch_until),
        "status": a.status,
        "closed_at": rfc3339(a.closed_at) if a.closed_at else None,
        "close_reason": a.close_reason,
        "outcome": a.outcome,
    }
