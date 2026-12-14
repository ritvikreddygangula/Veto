"""A small in-memory Store for API tests. Not the product store: one lock for everything."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from ulid import ULID

from veto.state.base import (
    CallRecord,
    CheckInput,
    ConflictError,
    Decide,
    NotFoundError,
    Outcome,
    RunView,
    check_pending,
    check_reportable,
    run_state_from,
    status_for,
    utc_now,
)


@dataclass
class _Run:
    run_id: str
    agent_id: str
    started_at: datetime
    calls: list[CallRecord] = field(default_factory=list)


class FakeStore:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._runs: dict[str, _Run] = {}
        self._calls: dict[str, CallRecord] = {}
        self.ping_error: Exception | None = None
        self.closed = False
        self.opened = False

    async def check(self, inp: CheckInput, decide: Decide) -> tuple[CallRecord, bool]:
        async with self._lock:
            run = self._runs.get(inp.run_id)
            if run is None:
                run = _Run(inp.run_id, inp.agent_id, utc_now())
                self._runs[inp.run_id] = run
            if inp.idempotency_key is not None:
                for rec in run.calls:
                    if rec.idempotency_key == inp.idempotency_key:
                        if rec.tool != inp.tool or rec.args != inp.args:
                            raise ConflictError(
                                "idempotency_key was already used with a different tool or args"
                            )
                        return rec, True
            decided = decide(run_state_from(self._view(run)))
            rec = CallRecord(
                call_id=f"call_{ULID()}",
                run_id=run.run_id,
                seq=len(run.calls) + 1,
                tool=inp.tool,
                args=inp.args,
                context=inp.context,
                decision=decided.decision.decision,
                violations=list(decided.decision.violations),
                policy_version=decided.decision.policy_version,
                status=status_for(decided.decision.decision),
                result={},
                idempotency_key=inp.idempotency_key,
                latency_us=decided.latency_us,
                observed_decision=decided.observed,
                created_at=utc_now(),
                reported_at=None,
            )
            run.calls.append(rec)
            self._calls[rec.call_id] = rec
            return rec, False

    async def report_result(self, call_id: str, status: str, result: dict[str, Any]) -> None:
        async with self._lock:
            rec = self._calls.get(call_id)
            if rec is None:
                raise NotFoundError(f"call {call_id} not found")
            check_reportable(rec.decision, rec.status)
            new = replace(rec, status=status, result=result, reported_at=utc_now())
            run = self._runs[rec.run_id]
            run.calls[rec.seq - 1] = new
            self._calls[call_id] = new

    async def decide_approval(
        self,
        call_id: str,
        outcome: Outcome,
        reviewer: str,
        reason: str,
        feedback: Any = None,
    ) -> CallRecord:
        async with self._lock:
            rec = self._calls.get(call_id)
            if rec is None:
                raise NotFoundError(f"call {call_id} not found")
            check_pending(rec.status)
            new = replace(
                rec, status=outcome, reviewer=reviewer, review_reason=reason, reviewed_at=utc_now()
            )
            self._runs[rec.run_id].calls[rec.seq - 1] = new
            self._calls[call_id] = new
            return new

    async def list_feedback(self, **_: Any) -> list[Any]:
        return []

    async def purge_feedback(self, before: datetime) -> int:
        return 0

    async def publish_policy(self, pv: Any, expected_active: str | None) -> Any:
        return pv

    async def activate_policy(self, version: str, expected_active: str | None, actor: str) -> Any:
        raise NotFoundError(f"policy version {version} not found")

    async def get_active_policy(self) -> Any:
        return None

    async def get_policy_version(self, version: str) -> Any:
        raise NotFoundError(f"policy version {version} not found")

    async def list_policy_versions(self, limit: int = 100) -> list[Any]:
        return []

    async def list_activations(self, limit: int = 100) -> list[Any]:
        return []

    async def put_policy_version(self, pv: Any) -> Any:
        return pv

    async def add_suggestion(self, s: Any) -> Any:
        return s

    async def get_suggestion(self, suggestion_id: str) -> Any:
        raise NotFoundError(f"suggestion {suggestion_id} not found")

    async def list_suggestions(self, status: str | None = None, limit: int = 100) -> list[Any]:
        return []

    async def decide_suggestion(
        self,
        suggestion_id: str,
        status: str,
        reviewer: str,
        reason: str,
        accepted_version: str | None = None,
    ) -> Any:
        raise NotFoundError(f"suggestion {suggestion_id} not found")

    async def set_auto_setting(self, s: Any) -> Any:
        return s

    async def get_auto_setting(self, tool: str) -> Any:
        return None

    async def list_auto_settings(self) -> list[Any]:
        return []

    async def add_auto_activation(self, a: Any) -> Any:
        return a

    async def get_auto_activation(self, activation_id: str) -> Any:
        raise NotFoundError(f"activation {activation_id} not found")

    async def list_auto_activations(
        self, tool: str | None = None, status: str | None = None, limit: int = 100
    ) -> list[Any]:
        return []

    async def close_auto_activation(
        self, activation_id: str, status: str, reason: str, outcome: dict[str, Any], at: Any
    ) -> Any:
        raise NotFoundError(f"activation {activation_id} not found")

    async def call_stats(self, tool: str, start: Any, end: Any, version: str | None = None) -> Any:
        raise NotImplementedError

    async def set_shadow_candidate(self, version: str | None, actor: str) -> Any:
        raise NotFoundError(f"policy version {version} not found")

    async def get_shadow_candidate(self) -> Any:
        return None

    async def shadow_report(self, version: str, limit: int = 50, expected: Any = None) -> Any:
        from veto.state.shadow_report import build_report

        return build_report(
            version, checks=0, disagreements=0, first_at=None, last_at=None, rows=[]
        )

    async def record_shadow(self, call_id: str, result: Any) -> None:
        rec = self._calls.get(call_id)
        if rec is None:
            raise NotFoundError(f"call {call_id} not found")
        if rec.shadow is None:
            new = replace(rec, shadow=result)
            self._runs[rec.run_id].calls[rec.seq - 1] = new
            self._calls[call_id] = new

    async def list_pending(self, limit: int = 100) -> list[CallRecord]:
        pending = [r for r in self._calls.values() if r.status == "pending_approval"]
        pending.sort(key=lambda r: (r.created_at, r.call_id))
        return pending[:limit]

    async def list_calls(self, limit: int = 100_000) -> list[CallRecord]:
        calls = sorted(self._calls.values(), key=lambda r: (r.created_at, r.call_id))
        return calls[:limit]

    async def search_calls(
        self,
        *,
        tool: str | None = None,
        decision: str | None = None,
        status: str | None = None,
        run_id: str | None = None,
        before: str | None = None,
        limit: int = 50,
    ) -> list[CallRecord]:
        calls = list(self._calls.values())
        calls = [
            r
            for r in calls
            if (tool is None or r.tool == tool)
            and (decision is None or r.decision == decision)
            and (status is None or r.status == status)
            and (run_id is None or r.run_id == run_id)
            and (before is None or r.call_id < before)
        ]
        calls.sort(key=lambda r: r.call_id, reverse=True)
        return [r for r in calls[:limit]]

    async def calls_for_user(
        self,
        user_id: str,
        since: datetime,
        exclude_call_id: str | None = None,
        limit: int = 50,
    ) -> list[CallRecord]:
        calls = [
            r
            for r in self._calls.values()
            if isinstance(r.context.get("user_id"), str)
            and r.context["user_id"] == user_id
            and r.created_at >= since
            and r.call_id != exclude_call_id
        ]
        calls.sort(key=lambda r: r.call_id, reverse=True)
        return [r for r in calls[:limit]]

    async def get_call(self, call_id: str) -> CallRecord:
        rec = self._calls.get(call_id)
        if rec is None:
            raise NotFoundError(f"call {call_id} not found")
        return rec

    async def get_run(self, run_id: str) -> RunView:
        async with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                raise NotFoundError(f"run {run_id} not found")
            return self._view(run)

    async def ping(self) -> None:
        if self.ping_error is not None:
            raise self.ping_error

    async def open(self) -> None:
        self.opened = True

    async def close(self) -> None:
        self.closed = True

    @staticmethod
    def _view(run: _Run) -> RunView:
        return RunView(run.run_id, run.agent_id, run.started_at, list(run.calls))
