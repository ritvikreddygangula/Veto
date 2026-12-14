"""In-memory store: a dict of runs, one asyncio lock per run (spec section 5)."""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal

from ulid import ULID

from veto.feedback import FeedbackEntry, FeedbackRecord
from veto.state import shadow_report as shadow
from veto.state.base import (
    Activation,
    AutoActivation,
    AutoSetting,
    CallRecord,
    CallStats,
    CheckInput,
    ConflictError,
    Decide,
    NotFoundError,
    Outcome,
    PolicyVersion,
    RunView,
    ShadowCandidate,
    ShadowReport,
    ShadowResult,
    Suggestion,
    check_pending,
    check_reportable,
    json_equal,
    run_state_from,
    status_for,
    utc_now,
)
from veto.state.shadow_report import build_report


@dataclass(slots=True)
class _Run:
    agent_id: str
    started_at: datetime
    records: list[CallRecord] = field(default_factory=list)
    keys: dict[str, str] = field(default_factory=dict)
    index: dict[str, int] = field(default_factory=dict)


def _copy(rec: CallRecord) -> CallRecord:
    return replace(
        rec,
        args=copy.deepcopy(rec.args),
        violations=list(rec.violations),
        result=copy.deepcopy(rec.result),
        context=copy.deepcopy(rec.context),
        shadow=rec.shadow,
    )


class MemoryStore:
    def __init__(self, clock: Callable[[], datetime] = utc_now) -> None:
        self._clock = clock
        self._runs: dict[str, _Run] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._call_run: dict[str, str] = {}
        self._feedback: list[FeedbackRecord] = []
        self._versions: dict[str, PolicyVersion] = {}
        self._activations: list[Activation] = []
        self._policy_lock = asyncio.Lock()
        self._shadow_sets: list[ShadowCandidate] = []
        self._suggestions: dict[str, Suggestion] = {}
        self._auto_settings: dict[str, AutoSetting] = {}
        self._auto_activations: dict[str, AutoActivation] = {}

    def _lock(self, run_id: str) -> asyncio.Lock:
        return self._locks.setdefault(run_id, asyncio.Lock())

    def _view(self, run_id: str, run: _Run) -> RunView:
        return RunView(
            run_id=run_id,
            agent_id=run.agent_id,
            started_at=run.started_at,
            calls=[_copy(r) for r in run.records],
        )

    async def check(self, inp: CheckInput, decide: Decide) -> tuple[CallRecord, bool]:
        async with self._lock(inp.run_id):
            existing = self._runs.get(inp.run_id)
            # A new run is only stored once its first record is, so a failed decide
            # or clock leaves nothing behind.
            run = existing or _Run(agent_id=inp.agent_id, started_at=self._clock())
            if inp.idempotency_key is not None:
                stored_id = run.keys.get(inp.idempotency_key)
                if stored_id is not None:
                    stored = run.records[run.index[stored_id]]
                    if stored.tool == inp.tool and json_equal(stored.args, inp.args):
                        return _copy(stored), True
                    raise ConflictError("idempotency_key reused with different tool or args")
            # The engine is pure, so it reads the stored records directly. Copying the
            # whole run here made every check O(n) deep copies.
            view = RunView(inp.run_id, run.agent_id, run.started_at, list(run.records))
            decided = decide(run_state_from(view))
            record = CallRecord(
                call_id="call_" + str(ULID()),
                run_id=inp.run_id,
                seq=len(run.records) + 1,
                tool=inp.tool,
                args=copy.deepcopy(inp.args),
                context=copy.deepcopy(inp.context),
                decision=decided.decision.decision,
                violations=list(decided.decision.violations),
                policy_version=decided.decision.policy_version,
                status=status_for(decided.decision.decision),
                result={},
                idempotency_key=inp.idempotency_key,
                latency_us=decided.latency_us,
                observed_decision=decided.observed,
                created_at=self._clock(),
                reported_at=None,
            )
            run.index[record.call_id] = len(run.records)
            if inp.idempotency_key is not None:
                run.keys[inp.idempotency_key] = record.call_id
            run.records.append(record)
            self._call_run[record.call_id] = inp.run_id
            if existing is None:
                self._runs[inp.run_id] = run
            return _copy(record), False

    async def report_result(self, call_id: str, status: str, result: dict[str, Any]) -> None:
        run_id = self._call_run.get(call_id)
        if run_id is None:
            raise NotFoundError(f"call {call_id} not found")
        async with self._lock(run_id):
            run = self._runs[run_id]
            i = run.index[call_id]
            rec = run.records[i]
            check_reportable(rec.decision, rec.status)
            run.records[i] = replace(
                rec, status=status, result=copy.deepcopy(result), reported_at=self._clock()
            )

    async def decide_approval(
        self,
        call_id: str,
        outcome: Outcome,
        reviewer: str,
        reason: str,
        feedback: FeedbackEntry | None = None,
    ) -> CallRecord:
        run_id = self._call_run.get(call_id)
        if run_id is None:
            raise NotFoundError(f"call {call_id} not found")
        async with self._lock(run_id):
            run = self._runs[run_id]
            i = run.index[call_id]
            rec = run.records[i]
            check_pending(rec.status)
            now = self._clock()
            decided = replace(
                rec, status=outcome, reviewer=reviewer, review_reason=reason, reviewed_at=now
            )
            row = (
                None
                if feedback is None
                else FeedbackRecord(str(ULID()), now, copy.deepcopy(feedback))
            )
            run.records[i] = decided
            if row is not None:
                self._feedback.append(row)
            return _copy(decided)

    async def list_feedback(
        self, *, tool: str | None = None, scope: str | None = None, limit: int = 100
    ) -> list[FeedbackRecord]:
        rows = [
            r
            for r in self._feedback
            if (tool is None or r.entry.tool == tool) and (scope is None or r.entry.scope == scope)
        ]
        rows.sort(key=lambda r: (r.created_at, r.feedback_id), reverse=True)
        return copy.deepcopy(rows[:limit])

    async def purge_feedback(self, before: datetime) -> int:
        kept = [r for r in self._feedback if r.created_at >= before]
        removed = len(self._feedback) - len(kept)
        self._feedback = kept
        return removed

    def _active_id(self) -> str | None:
        return self._activations[-1].version if self._activations else None

    async def publish_policy(self, pv: PolicyVersion, expected_active: str | None) -> PolicyVersion:
        async with self._policy_lock:
            active = self._active_id()
            if active == pv.version:
                return self._versions[active]
            if active != expected_active:
                raise ConflictError(f"the active version is {active}, not {expected_active}")
            now = self._clock()
            stored = self._versions.get(pv.version)
            if stored is None:
                stored = replace(pv, parent=active, created_at=now)
                self._versions[pv.version] = stored
            self._activations.append(Activation(pv.version, active, pv.author, now))
            return stored

    async def activate_policy(
        self, version: str, expected_active: str | None, actor: str
    ) -> PolicyVersion:
        async with self._policy_lock:
            stored = self._versions.get(version)
            if stored is None:
                raise NotFoundError(f"policy version {version} not found")
            active = self._active_id()
            if active == version:
                return stored
            if expected_active is not None and active != expected_active:
                raise ConflictError(f"the active version is {active}, not {expected_active}")
            self._activations.append(Activation(version, active, actor, self._clock()))
            return stored

    async def put_policy_version(self, pv: PolicyVersion) -> PolicyVersion:
        async with self._policy_lock:
            stored = self._versions.get(pv.version)
            if stored is None:
                stored = replace(pv, created_at=self._clock())
                self._versions[pv.version] = stored
            return stored

    async def add_suggestion(self, s: Suggestion) -> Suggestion:
        if any(o.candidate_version == s.candidate_version for o in self._suggestions.values()):
            raise ConflictError("this change was already suggested")
        stored = replace(
            s,
            id=str(ULID()),
            created_at=self._clock(),
            scope=copy.deepcopy(s.scope),
            gates=copy.deepcopy(s.gates),
            feedback_ids=list(s.feedback_ids),
        )
        self._suggestions[stored.id] = stored
        return stored

    async def get_suggestion(self, suggestion_id: str) -> Suggestion:
        found = self._suggestions.get(suggestion_id)
        if found is None:
            raise NotFoundError(f"suggestion {suggestion_id} not found")
        return found

    async def list_suggestions(
        self, status: str | None = None, limit: int = 100
    ) -> list[Suggestion]:
        rows = [s for s in self._suggestions.values() if status is None or s.status == status]
        rows.sort(key=lambda s: (s.created_at, s.id), reverse=True)
        return rows[:limit]

    async def decide_suggestion(
        self,
        suggestion_id: str,
        status: Literal["accepted", "rejected"],
        reviewer: str,
        reason: str,
        accepted_version: str | None = None,
    ) -> Suggestion:
        async with self._policy_lock:
            current = await self.get_suggestion(suggestion_id)
            if current.status != "proposed":
                raise ConflictError(f"suggestion is already {current.status}")
            decided = replace(
                current,
                status=status,
                decided_by=reviewer,
                decided_at=self._clock(),
                decision_reason=reason,
                accepted_version=accepted_version,
            )
            self._suggestions[suggestion_id] = decided
            return decided

    async def set_auto_setting(self, s: AutoSetting) -> AutoSetting:
        stored = replace(s, limits=copy.deepcopy(s.limits), updated_at=self._clock())
        self._auto_settings[s.tool] = stored
        return stored

    async def get_auto_setting(self, tool: str) -> AutoSetting | None:
        return self._auto_settings.get(tool)

    async def list_auto_settings(self) -> list[AutoSetting]:
        return [self._auto_settings[t] for t in sorted(self._auto_settings)]

    async def add_auto_activation(self, a: AutoActivation) -> AutoActivation:
        if any(o.version == a.version for o in self._auto_activations.values()):
            raise ConflictError("this version already has an automatic activation")
        stored = replace(
            a,
            id=str(ULID()),
            status="watching",
            diff=copy.deepcopy(a.diff),
            evidence=copy.deepcopy(a.evidence),
            gates=copy.deepcopy(a.gates),
            authority=copy.deepcopy(a.authority),
            outcome={},
        )
        self._auto_activations[stored.id] = stored
        return stored

    async def get_auto_activation(self, activation_id: str) -> AutoActivation:
        found = self._auto_activations.get(activation_id)
        if found is None:
            raise NotFoundError(f"activation {activation_id} not found")
        return found

    async def list_auto_activations(
        self, tool: str | None = None, status: str | None = None, limit: int = 100
    ) -> list[AutoActivation]:
        rows = [
            a
            for a in self._auto_activations.values()
            if (tool is None or a.tool == tool) and (status is None or a.status == status)
        ]
        rows.sort(key=lambda a: (a.activated_at, a.id), reverse=True)
        return rows[:limit]

    async def close_auto_activation(
        self,
        activation_id: str,
        status: Literal["confirmed", "rolled_back", "superseded"],
        reason: str,
        outcome: dict[str, Any],
        at: datetime,
    ) -> AutoActivation:
        async with self._policy_lock:
            current = await self.get_auto_activation(activation_id)
            if current.status != "watching":
                raise ConflictError(f"activation is already {current.status}")
            closed = replace(
                current,
                status=status,
                closed_at=at,
                close_reason=reason,
                outcome=copy.deepcopy(outcome),
            )
            self._auto_activations[activation_id] = closed
            return closed

    async def call_stats(
        self, tool: str, start: datetime, end: datetime, version: str | None = None
    ) -> CallStats:
        by_decision: dict[str, int] = {}
        reported = failed = 0
        for run in self._runs.values():
            for rec in run.records:
                if rec.tool != tool or not (start <= rec.created_at < end):
                    continue
                if version is not None and rec.policy_version != version:
                    continue
                by_decision[rec.decision] = by_decision.get(rec.decision, 0) + 1
                if rec.status in ("succeeded", "failed"):
                    reported += 1
                    failed += rec.status == "failed"
        return CallStats(sum(by_decision.values()), by_decision, reported, failed)

    async def get_active_policy(self) -> PolicyVersion | None:
        active = self._active_id()
        return None if active is None else self._versions[active]

    async def get_policy_version(self, version: str) -> PolicyVersion:
        stored = self._versions.get(version)
        if stored is None:
            raise NotFoundError(f"policy version {version} not found")
        return stored

    async def list_policy_versions(self, limit: int = 100) -> list[PolicyVersion]:
        rows = sorted(
            self._versions.values(), key=lambda v: (v.created_at, v.version), reverse=True
        )
        return rows[:limit]

    async def list_activations(self, limit: int = 100) -> list[Activation]:
        return list(reversed(self._activations))[:limit]

    async def set_shadow_candidate(self, version: str | None, actor: str) -> ShadowCandidate:
        async with self._policy_lock:
            if version is not None and version not in self._versions:
                raise NotFoundError(f"policy version {version} not found")
            row = ShadowCandidate(version, actor, self._clock())
            self._shadow_sets.append(row)
            return row

    async def get_shadow_candidate(self) -> ShadowCandidate | None:
        return self._shadow_sets[-1] if self._shadow_sets else None

    async def shadow_report(
        self,
        version: str,
        limit: int = 50,
        expected: Callable[[CallRecord], bool] | None = None,
    ) -> ShadowReport:
        shadowed = [
            r
            for run in self._runs.values()
            for r in run.records
            if r.shadow is not None and r.shadow.version == version
        ]
        differing = sorted(
            (r for r in shadowed if r.shadow is not None and r.shadow.decision != r.decision),
            key=lambda r: (r.created_at, r.call_id),
            reverse=True,
        )
        times = [r.created_at for r in shadowed]
        return build_report(
            version,
            checks=len(shadowed),
            disagreements=len(differing),
            first_at=min(times, default=None),
            last_at=max(times, default=None),
            rows=differing[: shadow.SCAN_CAP],
            limit=limit,
            expected=expected,
        )

    async def record_shadow(self, call_id: str, result: ShadowResult) -> None:
        run_id = self._call_run.get(call_id)
        if run_id is None:
            raise NotFoundError(f"call {call_id} not found")
        async with self._lock(run_id):
            run = self._runs[run_id]
            i = run.index[call_id]
            rec = run.records[i]
            if rec.shadow is None:
                run.records[i] = replace(rec, shadow=result)

    async def list_pending(self, limit: int = 100) -> list[CallRecord]:
        pending = [
            r for run in self._runs.values() for r in run.records if r.status == "pending_approval"
        ]
        pending.sort(key=lambda r: (r.created_at, r.call_id))
        return [_copy(r) for r in pending[:limit]]

    async def list_calls(self, limit: int = 100_000) -> list[CallRecord]:
        calls = [r for run in self._runs.values() for r in run.records]
        calls.sort(key=lambda r: (r.created_at, r.call_id))
        return [_copy(r) for r in calls[:limit]]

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
        calls = [r for run in self._runs.values() for r in run.records]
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
        return [_copy(r) for r in calls[:limit]]

    async def calls_for_user(
        self,
        user_id: str,
        since: datetime,
        exclude_call_id: str | None = None,
        limit: int = 50,
    ) -> list[CallRecord]:
        calls = [
            r
            for run in self._runs.values()
            for r in run.records
            if isinstance(r.context.get("user_id"), str)
            and r.context["user_id"] == user_id
            and r.created_at >= since
            and r.call_id != exclude_call_id
        ]
        calls.sort(key=lambda r: r.call_id, reverse=True)
        return [_copy(r) for r in calls[:limit]]

    async def get_call(self, call_id: str) -> CallRecord:
        run_id = self._call_run.get(call_id)
        if run_id is None:
            raise NotFoundError(f"call {call_id} not found")
        run = self._runs[run_id]
        return _copy(run.records[run.index[call_id]])

    async def get_run(self, run_id: str) -> RunView:
        run = self._runs.get(run_id)
        if run is None:
            raise NotFoundError(f"run {run_id} not found")
        return self._view(run_id, run)

    async def open(self) -> None:
        return None

    async def ping(self) -> None:
        return None

    async def close(self) -> None:
        return None
