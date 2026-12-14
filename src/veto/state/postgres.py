"""Postgres store: the same contract as MemoryStore, with the run row as the lock (spec 11, 12)."""

from __future__ import annotations

import asyncio
import copy
import weakref
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from ulid import ULID

from veto.engine import Violation
from veto.feedback import Conditions, FeedbackEntry, FeedbackRecord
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
    run_state_from,
    status_for,
    utc_now,
)
from veto.state.migrate import migrate
from veto.state.shadow_report import build_report

_CALL_COLUMNS = (
    "call_id, run_id, seq, tool, args, decision, violations, policy_version, status, result,"
    " idempotency_key, latency_us, created_at, reported_at, reviewer, review_reason, reviewed_at,"
    " context, shadow, observed_decision"
)


class PostgresStore:
    """A Store on a psycopg connection pool.

    Every check is one transaction that locks the run's row with SELECT ... FOR UPDATE,
    so checks on one run are serialized across connections and across processes.
    Timestamps come from the clock, never from now() in SQL, so both stores agree.
    """

    def __init__(
        self,
        database_url: str,
        *,
        clock: Callable[[], datetime] = utc_now,
        min_size: int = 1,
        max_size: int = 10,
        open_timeout: float = 10.0,
        connect_timeout: int = 5,
        application_name: str = "veto",
    ) -> None:
        self._clock = clock
        self._open_timeout = open_timeout
        self._pool = AsyncConnectionPool(
            database_url,
            min_size=min_size,
            max_size=max_size,
            open=False,
            timeout=5.0,  # how long a request waits for a free connection
            # A database restart kills idle connections; check each one before handing it
            # out so the first request afterwards reconnects instead of failing.
            check=AsyncConnectionPool.check_connection,
            kwargs={"connect_timeout": connect_timeout, "application_name": application_name},
        )
        self._migrated = False
        # One waiter per run per process. Without it, checks queued on a run that another
        # process holds would each sit on a pooled connection, and checks on every other
        # run would time out waiting for one. Entries vanish once no check holds them.
        self._run_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )

    async def open(self) -> None:
        """Open the pool and apply migrations. Raises psycopg.OperationalError if unreachable."""
        await self._pool.open(wait=True, timeout=self._open_timeout)
        if not self._migrated:
            async with self._pool.connection() as conn:
                await migrate(conn)
            self._migrated = True

    async def close(self) -> None:
        await self._pool.close()

    async def ping(self) -> None:
        async with self._pool.connection() as conn:
            await conn.execute("SELECT 1")

    def _run_lock(self, run_id: str) -> asyncio.Lock:
        lock = self._run_locks.get(run_id)
        if lock is None:
            lock = asyncio.Lock()
            self._run_locks[run_id] = lock
        return lock

    async def check(self, inp: CheckInput, decide: Decide) -> tuple[CallRecord, bool]:
        async with self._run_lock(inp.run_id):
            return await self._check(inp, decide)

    async def _check(self, inp: CheckInput, decide: Decide) -> tuple[CallRecord, bool]:
        async with self._pool.connection() as conn, conn.transaction():
            run = await _lock_run(conn, inp.run_id)
            if run is None:
                # Racing first checks both insert; ON CONFLICT makes the loser wait for the
                # winner's commit and then do nothing. Either way the row is locked next.
                await conn.execute(
                    "INSERT INTO runs (run_id, agent_id, started_at) VALUES (%s, %s, %s)"
                    " ON CONFLICT (run_id) DO NOTHING",
                    (inp.run_id, inp.agent_id, self._clock()),
                )
                run = await _lock_run(conn, inp.run_id)
                assert run is not None
            agent_id, started_at = run
            cur = await conn.execute(
                f"SELECT {_CALL_COLUMNS} FROM calls WHERE run_id = %s ORDER BY seq",
                (inp.run_id,),
            )
            calls = [_record(row) for row in await cur.fetchall()]

            if inp.idempotency_key is not None:
                for stored in calls:
                    if stored.idempotency_key == inp.idempotency_key:
                        # Compare as jsonb, the way the args were stored: a float such as
                        # 1e23 loads back as an exact int, which Python would call unequal.
                        cur = await conn.execute(
                            "SELECT args = %s FROM calls WHERE call_id = %s",
                            (Jsonb(inp.args), stored.call_id),
                        )
                        same = await cur.fetchone()
                        if stored.tool == inp.tool and same is not None and same[0]:
                            return stored, True
                        raise ConflictError("idempotency_key reused with different tool or args")

            view = RunView(inp.run_id, agent_id, _utc(started_at), calls)
            decided = decide(run_state_from(view))
            decision = decided.decision
            record = CallRecord(
                call_id="call_" + str(ULID()),
                run_id=inp.run_id,
                seq=(calls[-1].seq if calls else 0) + 1,
                tool=inp.tool,
                args=copy.deepcopy(inp.args),
                context=copy.deepcopy(inp.context),
                decision=decision.decision,
                violations=list(decision.violations),
                policy_version=decision.policy_version,
                status=status_for(decision.decision),
                result={},
                idempotency_key=inp.idempotency_key,
                latency_us=decided.latency_us,
                created_at=self._clock(),
                reported_at=None,
                observed_decision=decided.observed,
            )
            await conn.execute(
                f"INSERT INTO calls ({_CALL_COLUMNS})"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                " NULL, NULL, NULL, %s, NULL, %s)",
                (
                    record.call_id,
                    record.run_id,
                    record.seq,
                    record.tool,
                    Jsonb(record.args),
                    record.decision,
                    Jsonb([_violation_json(v) for v in record.violations]),
                    record.policy_version,
                    record.status,
                    Jsonb(record.result),
                    record.idempotency_key,
                    record.latency_us,
                    record.created_at,
                    None,
                    Jsonb(record.context),
                    record.observed_decision,
                ),
            )
            return record, False

    async def report_result(self, call_id: str, status: str, result: dict[str, Any]) -> None:
        async with self._pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                "SELECT decision, status FROM calls WHERE call_id = %s FOR UPDATE", (call_id,)
            )
            row = await cur.fetchone()
            if row is None:
                raise NotFoundError(f"call {call_id} not found")
            decision, current = row
            check_reportable(decision, current)
            await conn.execute(
                "UPDATE calls SET status = %s, result = %s, reported_at = %s WHERE call_id = %s",
                (status, Jsonb(result), self._clock(), call_id),
            )

    async def decide_approval(
        self,
        call_id: str,
        outcome: Outcome,
        reviewer: str,
        reason: str,
        feedback: FeedbackEntry | None = None,
    ) -> CallRecord:
        async with self._pool.connection() as conn, conn.transaction():
            cur = await conn.execute("SELECT run_id FROM calls WHERE call_id = %s", (call_id,))
            found = await cur.fetchone()
            if found is None:
                raise NotFoundError(f"call {call_id} not found")
            # Lock the run first, as check does, so a decision and a check on one run
            # serialize and the check sees either the old status or the new one.
            await _lock_run(conn, found[0])
            cur = await conn.execute(
                "SELECT status FROM calls WHERE call_id = %s FOR UPDATE", (call_id,)
            )
            row = await cur.fetchone()
            assert row is not None
            check_pending(row[0])
            now = self._clock()
            cur = await conn.execute(
                "UPDATE calls SET status = %s, reviewer = %s, review_reason = %s,"
                f" reviewed_at = %s WHERE call_id = %s RETURNING {_CALL_COLUMNS}",
                (outcome, reviewer, reason, now, call_id),
            )
            record = _record(await _one(cur))
            if feedback is not None:
                # Same transaction: if this insert fails, the status change rolls back too.
                await conn.execute(
                    f"INSERT INTO feedback ({_FEEDBACK_COLUMNS}) VALUES (%s, %s, %s, %s, %s,"
                    " %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        str(ULID()),
                        feedback.call_id,
                        feedback.run_id,
                        feedback.agent_id,
                        feedback.tool,
                        Jsonb(feedback.args),
                        feedback.policy_version,
                        Jsonb(feedback.violations),
                        feedback.outcome,
                        feedback.reviewer,
                        feedback.reason,
                        feedback.scope,
                        Jsonb(feedback.conditions.to_json()),
                        feedback.learnable,
                        now,
                        Jsonb(feedback.context),
                    ),
                )
            return record

    async def list_feedback(
        self, *, tool: str | None = None, scope: str | None = None, limit: int = 100
    ) -> list[FeedbackRecord]:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT {_FEEDBACK_COLUMNS} FROM feedback"
                " WHERE (%s::text IS NULL OR tool = %s) AND (%s::text IS NULL OR scope = %s)"
                " ORDER BY created_at DESC, feedback_id DESC LIMIT %s",
                (tool, tool, scope, scope, limit),
            )
            return [_feedback(row) for row in await cur.fetchall()]

    async def purge_feedback(self, before: datetime) -> int:
        async with self._pool.connection() as conn:
            cur = await conn.execute("DELETE FROM feedback WHERE created_at < %s", (before,))
            return cur.rowcount

    async def _lock_policies(self, conn: psycopg.AsyncConnection[Any]) -> str | None:
        """Take the one lock every publish and activate shares; return the active version."""
        await conn.execute("SELECT pg_advisory_xact_lock(%s)", (_POLICY_LOCK_KEY,))
        cur = await conn.execute(
            "SELECT version FROM policy_activations ORDER BY activation_id DESC LIMIT 1"
        )
        row = await cur.fetchone()
        return None if row is None else str(row[0])

    async def publish_policy(self, pv: PolicyVersion, expected_active: str | None) -> PolicyVersion:
        async with self._pool.connection() as conn, conn.transaction():
            active = await self._lock_policies(conn)
            if active == pv.version:
                return await self._version(conn, active)
            if active != expected_active:
                raise ConflictError(f"the active version is {active}, not {expected_active}")
            now = self._clock()
            await conn.execute(
                "INSERT INTO policy_versions (version, content, author, parent, created_at)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (version) DO NOTHING",
                (pv.version, pv.content, pv.author, active, now),
            )
            await conn.execute(
                "INSERT INTO policy_activations (version, previous, actor, at)"
                " VALUES (%s, %s, %s, %s)",
                (pv.version, active, pv.author, now),
            )
            return await self._version(conn, pv.version)

    async def activate_policy(
        self, version: str, expected_active: str | None, actor: str
    ) -> PolicyVersion:
        async with self._pool.connection() as conn, conn.transaction():
            active = await self._lock_policies(conn)
            stored = await self._version(conn, version)  # NotFoundError if unknown
            if active == version:
                return stored
            if expected_active is not None and active != expected_active:
                raise ConflictError(f"the active version is {active}, not {expected_active}")
            await conn.execute(
                "INSERT INTO policy_activations (version, previous, actor, at)"
                " VALUES (%s, %s, %s, %s)",
                (version, active, actor, self._clock()),
            )
            return stored

    async def _version(self, conn: psycopg.AsyncConnection[Any], version: str) -> PolicyVersion:
        cur = await conn.execute(
            f"SELECT {_VERSION_COLUMNS} FROM policy_versions WHERE version = %s", (version,)
        )
        row = await cur.fetchone()
        if row is None:
            raise NotFoundError(f"policy version {version} not found")
        return _policy_version(row)

    async def put_policy_version(self, pv: PolicyVersion) -> PolicyVersion:
        async with self._pool.connection() as conn, conn.transaction():
            await self._lock_policies(conn)
            await conn.execute(
                "INSERT INTO policy_versions (version, content, author, parent, created_at)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (version) DO NOTHING",
                (pv.version, pv.content, pv.author, pv.parent, self._clock()),
            )
            return await self._version(conn, pv.version)

    async def add_suggestion(self, s: Suggestion) -> Suggestion:
        sid = str(ULID())
        now = self._clock()
        async with self._pool.connection() as conn:
            try:
                await conn.execute(
                    f"INSERT INTO suggestions ({_SUGGESTION_INSERT})"
                    " VALUES (%s, 'proposed', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        sid, s.template, s.tool, s.rule_id, s.base_version, s.candidate_version,
                        s.content, Jsonb(s.scope), s.reason, Jsonb(s.feedback_ids),
                        Jsonb(s.gates), s.author, now,
                    ),
                )  # fmt: skip
            except psycopg.errors.UniqueViolation:
                raise ConflictError("this change was already suggested") from None
        return await self.get_suggestion(sid)

    async def get_suggestion(self, suggestion_id: str) -> Suggestion:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT {_SUGGESTION_COLUMNS} FROM suggestions WHERE id = %s", (suggestion_id,)
            )
            row = await cur.fetchone()
        if row is None:
            raise NotFoundError(f"suggestion {suggestion_id} not found")
        return _suggestion(row)

    async def list_suggestions(
        self, status: str | None = None, limit: int = 100
    ) -> list[Suggestion]:
        where = "" if status is None else "WHERE status = %s"
        params: tuple[Any, ...] = (limit,) if status is None else (status, limit)
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT {_SUGGESTION_COLUMNS} FROM suggestions {where}"
                " ORDER BY created_at DESC, id DESC LIMIT %s",
                params,
            )
            return [_suggestion(row) for row in await cur.fetchall()]

    async def decide_suggestion(
        self,
        suggestion_id: str,
        status: Literal["accepted", "rejected"],
        reviewer: str,
        reason: str,
        accepted_version: str | None = None,
    ) -> Suggestion:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE suggestions SET status = %s, decided_by = %s, decided_at = %s,"
                " decision_reason = %s, accepted_version = %s"
                " WHERE id = %s AND status = 'proposed' RETURNING id",
                (status, reviewer, self._clock(), reason, accepted_version, suggestion_id),
            )
            won = await cur.fetchone()
        current = await self.get_suggestion(suggestion_id)  # NotFoundError if unknown
        if won is None:
            raise ConflictError(f"suggestion is already {current.status}")
        return current

    async def set_auto_setting(self, s: AutoSetting) -> AutoSetting:
        now = self._clock()
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO auto_settings (tool, mode, limits, updated_by, updated_at)"
                " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (tool) DO UPDATE SET"
                " mode = EXCLUDED.mode, limits = EXCLUDED.limits,"
                " updated_by = EXCLUDED.updated_by, updated_at = EXCLUDED.updated_at",
                (s.tool, s.mode, Jsonb(s.limits), s.updated_by, now),
            )
        stored = await self.get_auto_setting(s.tool)
        assert stored is not None
        return stored

    async def get_auto_setting(self, tool: str) -> AutoSetting | None:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT tool, mode, limits, updated_by, updated_at FROM auto_settings"
                " WHERE tool = %s",
                (tool,),
            )
            row = await cur.fetchone()
        return None if row is None else _auto_setting(row)

    async def list_auto_settings(self) -> list[AutoSetting]:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT tool, mode, limits, updated_by, updated_at FROM auto_settings ORDER BY tool"
            )
            return [_auto_setting(row) for row in await cur.fetchall()]

    async def add_auto_activation(self, a: AutoActivation) -> AutoActivation:
        aid = str(ULID())
        async with self._pool.connection() as conn:
            try:
                await conn.execute(
                    f"INSERT INTO auto_activations ({_ACTIVATION_COLUMNS})"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'watching',"
                    " NULL, NULL, '{}')",
                    (
                        aid, a.tool, a.suggestion_id, a.version, a.previous, Jsonb(a.diff),
                        Jsonb(a.evidence), Jsonb(a.gates), Jsonb(a.authority), a.activated_at,
                        a.watch_until,
                    ),
                )  # fmt: skip
            except psycopg.errors.UniqueViolation:
                raise ConflictError("this version already has an automatic activation") from None
        return await self.get_auto_activation(aid)

    async def get_auto_activation(self, activation_id: str) -> AutoActivation:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT {_ACTIVATION_COLUMNS} FROM auto_activations WHERE id = %s",
                (activation_id,),
            )
            row = await cur.fetchone()
        if row is None:
            raise NotFoundError(f"activation {activation_id} not found")
        return _auto_activation(row)

    async def list_auto_activations(
        self, tool: str | None = None, status: str | None = None, limit: int = 100
    ) -> list[AutoActivation]:
        where, params = [], []
        if tool is not None:
            where.append("tool = %s")
            params.append(tool)
        if status is not None:
            where.append("status = %s")
            params.append(status)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT {_ACTIVATION_COLUMNS} FROM auto_activations {clause}"
                " ORDER BY activated_at DESC, id DESC LIMIT %s",
                (*params, limit),
            )
            return [_auto_activation(row) for row in await cur.fetchall()]

    async def close_auto_activation(
        self,
        activation_id: str,
        status: Literal["confirmed", "rolled_back", "superseded"],
        reason: str,
        outcome: dict[str, Any],
        at: datetime,
    ) -> AutoActivation:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE auto_activations SET status = %s, closed_at = %s, close_reason = %s,"
                " outcome = %s WHERE id = %s AND status = 'watching' RETURNING id",
                (status, at, reason, Jsonb(outcome), activation_id),
            )
            won = await cur.fetchone()
        current = await self.get_auto_activation(activation_id)  # NotFoundError if unknown
        if won is None:
            raise ConflictError(f"activation is already {current.status}")
        return current

    async def call_stats(
        self, tool: str, start: datetime, end: datetime, version: str | None = None
    ) -> CallStats:
        extra = "" if version is None else " AND policy_version = %s"
        params: tuple[Any, ...] = (tool, start, end) + (() if version is None else (version,))
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT decision, count(*),"
                " count(*) FILTER (WHERE status IN ('succeeded', 'failed')),"
                " count(*) FILTER (WHERE status = 'failed') FROM calls"
                f" WHERE tool = %s AND created_at >= %s AND created_at < %s{extra}"
                " GROUP BY decision",
                params,
            )
            rows = await cur.fetchall()
        by_decision = {r[0]: int(r[1]) for r in rows}
        return CallStats(
            sum(by_decision.values()),
            by_decision,
            sum(int(r[2]) for r in rows),
            sum(int(r[3]) for r in rows),
        )

    async def get_active_policy(self) -> PolicyVersion | None:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT v.version, v.content, v.author, v.parent, v.created_at"
                " FROM policy_activations a JOIN policy_versions v ON v.version = a.version"
                " ORDER BY a.activation_id DESC LIMIT 1"
            )
            row = await cur.fetchone()
        return None if row is None else _policy_version(row)

    async def get_policy_version(self, version: str) -> PolicyVersion:
        async with self._pool.connection() as conn:
            return await self._version(conn, version)

    async def list_policy_versions(self, limit: int = 100) -> list[PolicyVersion]:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT {_VERSION_COLUMNS} FROM policy_versions"
                " ORDER BY created_at DESC, version DESC LIMIT %s",
                (limit,),
            )
            return [_policy_version(row) for row in await cur.fetchall()]

    async def list_activations(self, limit: int = 100) -> list[Activation]:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT version, previous, actor, at FROM policy_activations"
                " ORDER BY activation_id DESC LIMIT %s",
                (limit,),
            )
            return [Activation(r[0], r[1], r[2], _utc(r[3])) for r in await cur.fetchall()]

    async def set_shadow_candidate(self, version: str | None, actor: str) -> ShadowCandidate:
        now = self._clock()
        async with self._pool.connection() as conn, conn.transaction():
            if version is not None:
                await self._version(conn, version)  # NotFoundError if unknown
            await conn.execute(
                "INSERT INTO shadow_candidates (version, actor, at) VALUES (%s, %s, %s)",
                (version, actor, now),
            )
        return ShadowCandidate(version, actor, now)

    async def get_shadow_candidate(self) -> ShadowCandidate | None:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT version, actor, at FROM shadow_candidates ORDER BY set_id DESC LIMIT 1"
            )
            row = await cur.fetchone()
        return None if row is None else ShadowCandidate(row[0], row[1], _utc(row[2]))

    async def shadow_report(
        self,
        version: str,
        limit: int = 50,
        expected: Callable[[CallRecord], bool] | None = None,
    ) -> ShadowReport:
        differs = "shadow->>'version' = %s AND shadow->>'decision' <> decision"
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT count(*), min(created_at), max(created_at) FROM calls"
                " WHERE shadow->>'version' = %s",
                (version,),
            )
            checks, first_at, last_at = await _one(cur)
            cur = await conn.execute(f"SELECT count(*) FROM calls WHERE {differs}", (version,))
            (disagreements,) = await _one(cur)
            cur = await conn.execute(
                f"SELECT {_CALL_COLUMNS} FROM calls WHERE {differs}"
                " ORDER BY created_at DESC, call_id DESC LIMIT %s",
                (version, shadow.SCAN_CAP),
            )
            rows = [_record(row) for row in await cur.fetchall()]
        return build_report(
            version,
            checks=checks,
            disagreements=disagreements,
            first_at=None if first_at is None else _utc(first_at),
            last_at=None if last_at is None else _utc(last_at),
            rows=rows,
            limit=limit,
            expected=expected,
        )

    async def record_shadow(self, call_id: str, result: ShadowResult) -> None:
        raw = {
            "version": result.version,
            "decision": result.decision,
            "violations": [_violation_json(v) for v in result.violations],
        }
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE calls SET shadow = %s WHERE call_id = %s AND shadow IS NULL",
                (Jsonb(raw), call_id),
            )
            if cur.rowcount == 0:
                found = await conn.execute("SELECT 1 FROM calls WHERE call_id = %s", (call_id,))
                if await found.fetchone() is None:
                    raise NotFoundError(f"call {call_id} not found")

    async def list_pending(self, limit: int = 100) -> list[CallRecord]:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT {_CALL_COLUMNS} FROM calls WHERE status = 'pending_approval'"
                " ORDER BY created_at, call_id LIMIT %s",
                (limit,),
            )
            return [_record(row) for row in await cur.fetchall()]

    async def list_calls(self, limit: int = 100_000) -> list[CallRecord]:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT {_CALL_COLUMNS} FROM calls ORDER BY created_at, call_id LIMIT %s",
                (limit,),
            )
            return [_record(row) for row in await cur.fetchall()]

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
        where: list[str] = []
        params: list[Any] = []
        for column, value in (
            ("tool", tool),
            ("decision", decision),
            ("status", status),
            ("run_id", run_id),
        ):
            if value is not None:
                where.append(f"{column} = %s")
                params.append(value)
        if before is not None:
            where.append("call_id < %s")
            params.append(before)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT {_CALL_COLUMNS} FROM calls{clause} ORDER BY call_id DESC LIMIT %s",
                (*params, limit),
            )
            return [_record(row) for row in await cur.fetchall()]

    async def calls_for_user(
        self,
        user_id: str,
        since: datetime,
        exclude_call_id: str | None = None,
        limit: int = 50,
    ) -> list[CallRecord]:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT {_CALL_COLUMNS} FROM calls"
                " WHERE jsonb_typeof(context -> 'user_id') = 'string'"
                " AND context ->> 'user_id' = %s AND created_at >= %s"
                " AND (%s::text IS NULL OR call_id <> %s)"
                " ORDER BY call_id DESC LIMIT %s",
                (user_id, since, exclude_call_id, exclude_call_id, limit),
            )
            return [_record(row) for row in await cur.fetchall()]

    async def get_call(self, call_id: str) -> CallRecord:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT {_CALL_COLUMNS} FROM calls WHERE call_id = %s", (call_id,)
            )
            row = await cur.fetchone()
        if row is None:
            raise NotFoundError(f"call {call_id} not found")
        return _record(row)

    async def get_run(self, run_id: str) -> RunView:
        async with self._pool.connection() as conn:
            cur = await conn.execute(
                "SELECT agent_id, started_at FROM runs WHERE run_id = %s", (run_id,)
            )
            run = await cur.fetchone()
            if run is None:
                raise NotFoundError(f"run {run_id} not found")
            cur = await conn.execute(
                f"SELECT {_CALL_COLUMNS} FROM calls WHERE run_id = %s ORDER BY seq", (run_id,)
            )
            calls = [_record(row) for row in await cur.fetchall()]
        agent_id, started_at = run
        return RunView(run_id, agent_id, _utc(started_at), calls)


async def _one(cur: psycopg.AsyncCursor[Any]) -> Sequence[Any]:
    row = await cur.fetchone()
    assert row is not None
    return tuple(row)


async def _lock_run(conn: psycopg.AsyncConnection[Any], run_id: str) -> tuple[str, datetime] | None:
    cur = await conn.execute(
        "SELECT agent_id, started_at FROM runs WHERE run_id = %s FOR UPDATE", (run_id,)
    )
    row = await cur.fetchone()
    return None if row is None else (row[0], row[1])


def _utc(value: datetime) -> datetime:
    # timestamptz comes back in the session's time zone; the API and the engine use UTC.
    return value.astimezone(UTC)


def _violation_json(v: Violation) -> dict[str, Any]:
    out: dict[str, Any] = {
        "policy_id": v.policy_id,
        "effect": v.effect,
        "message": v.message,
        "error": v.error,
    }
    if v.fix:
        out["fix"] = v.fix
    return out


_POLICY_LOCK_KEY = 0x76657430  # "vet0": one lock for every publish and activate
_VERSION_COLUMNS = "version, content, author, parent, created_at"


_SUGGESTION_COLUMNS = (
    "id, status, template, tool, rule_id, base_version, candidate_version, content, scope,"
    " reason, feedback_ids, gates, author, created_at, decided_by, decided_at, decision_reason,"
    " accepted_version"
)
_SUGGESTION_INSERT = (
    "id, status, template, tool, rule_id, base_version, candidate_version, content, scope,"
    " reason, feedback_ids, gates, author, created_at"
)


def _suggestion(row: Sequence[Any]) -> Suggestion:
    return Suggestion(
        id=row[0],
        status=row[1],
        template=row[2],
        tool=row[3],
        rule_id=row[4],
        base_version=row[5],
        candidate_version=row[6],
        content=row[7],
        scope=row[8],
        reason=row[9],
        feedback_ids=row[10],
        gates=row[11],
        author=row[12],
        created_at=_utc(row[13]),
        decided_by=row[14],
        decided_at=None if row[15] is None else _utc(row[15]),
        decision_reason=row[16],
        accepted_version=row[17],
    )


_ACTIVATION_COLUMNS = (
    "id, tool, suggestion_id, version, previous, diff, evidence, gates, authority,"
    " activated_at, watch_until, status, closed_at, close_reason, outcome"
)


def _auto_setting(row: Sequence[Any]) -> AutoSetting:
    return AutoSetting(row[0], row[1], row[2], row[3], _utc(row[4]))


def _auto_activation(row: Sequence[Any]) -> AutoActivation:
    return AutoActivation(
        id=row[0],
        tool=row[1],
        suggestion_id=row[2],
        version=row[3],
        previous=row[4],
        diff=row[5],
        evidence=row[6],
        gates=row[7],
        authority=row[8],
        activated_at=_utc(row[9]),
        watch_until=_utc(row[10]),
        status=row[11],
        closed_at=None if row[12] is None else _utc(row[12]),
        close_reason=row[13],
        outcome=row[14],
    )


def _policy_version(row: Sequence[Any]) -> PolicyVersion:
    return PolicyVersion(row[0], row[1], row[2], row[3], _utc(row[4]))


_FEEDBACK_COLUMNS = (
    "feedback_id, call_id, run_id, agent_id, tool, args, policy_version, violations, outcome,"
    " reviewer, reason, scope, conditions, learnable, created_at, context"
)


def _feedback(row: Sequence[Any]) -> FeedbackRecord:
    (fid, call_id, run_id, agent_id, tool, args, version, violations, outcome) = row[:9]
    reviewer, reason, scope, conditions, _learnable, created_at, context = row[9:]
    entry = FeedbackEntry(
        call_id=call_id,
        run_id=run_id,
        agent_id=agent_id,
        tool=tool,
        args=args,
        policy_version=version,
        violations=violations,
        outcome=outcome,
        reviewer=reviewer,
        reason=reason,
        scope=scope,
        conditions=Conditions(
            {k: float(v) for k, v in conditions.get("arg_max", {}).items()},
            conditions.get("arg_equals", {}),
            conditions.get("agent_id"),
        ),
        context=context,
    )
    return FeedbackRecord(fid, _utc(created_at), entry)


def _record(row: Sequence[Any]) -> CallRecord:
    (
        call_id,
        run_id,
        seq,
        tool,
        args,
        decision,
        violations,
        policy_version,
        status,
        result,
        idempotency_key,
        latency_us,
        created_at,
        reported_at,
        reviewer,
        review_reason,
        reviewed_at,
        context,
        shadow,
        observed_decision,
    ) = row
    return CallRecord(
        call_id=call_id,
        run_id=run_id,
        seq=seq,
        tool=tool,
        args=args,
        decision=decision,
        violations=[Violation(**v) for v in violations],
        policy_version=policy_version,
        status=status,
        result=result,
        idempotency_key=idempotency_key,
        latency_us=latency_us,
        created_at=_utc(created_at),
        reported_at=None if reported_at is None else _utc(reported_at),
        reviewer=reviewer,
        review_reason=review_reason,
        reviewed_at=None if reviewed_at is None else _utc(reviewed_at),
        context=context,
        shadow=None if shadow is None else _shadow(shadow),
        observed_decision=observed_decision,
    )


def _shadow(raw: dict[str, Any]) -> ShadowResult:
    return ShadowResult(
        raw["version"], raw["decision"], [Violation(**v) for v in raw["violations"]]
    )
