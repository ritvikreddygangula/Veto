import asyncio
import os
from collections.abc import AsyncIterator
from importlib import resources

import psycopg
import pytest

from veto.state.migrate import MIGRATIONS_PACKAGE, migrate

URL = os.environ.get("VETO_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="VETO_TEST_DATABASE_URL not set")


def test_migrations_ship_in_package() -> None:
    names = [p.name for p in resources.files(MIGRATIONS_PACKAGE).iterdir()]
    assert "001_init.sql" in names
    assert "002_approvals.sql" in names
    assert "003_feedback.sql" in names
    assert "004_policy_versions.sql" in names
    assert "005_trusted_context.sql" in names
    assert "006_shadow.sql" in names
    assert "007_suggestions.sql" in names
    assert "008_auto.sql" in names
    assert "009_observed.sql" in names
    assert "010_user_history.sql" in names


async def _connect() -> psycopg.AsyncConnection:
    assert URL
    return await psycopg.AsyncConnection.connect(URL, autocommit=True)


@pytest.fixture
async def empty_db() -> AsyncIterator[None]:
    async with await _connect() as conn:
        await conn.execute(
            "DROP TABLE IF EXISTS calls, runs, feedback, policy_activations,"
            " shadow_candidates, suggestions, auto_settings, auto_activations,"
            " policy_versions, schema_migrations"
        )
    yield


@needs_db
async def test_migrate_applies_once_and_records(empty_db: None) -> None:
    async with await _connect() as conn:
        assert await migrate(conn) == [
            "001_init.sql",
            "002_approvals.sql",
            "003_feedback.sql",
            "004_policy_versions.sql",
            "005_trusted_context.sql",
            "006_shadow.sql",
            "007_suggestions.sql",
            "008_auto.sql",
            "009_observed.sql",
            "010_user_history.sql",
        ]
        assert await migrate(conn) == []
        rows = await (await conn.execute("SELECT filename FROM schema_migrations")).fetchall()
    assert rows == [
        ("001_init.sql",),
        ("002_approvals.sql",),
        ("003_feedback.sql",),
        ("004_policy_versions.sql",),
        ("005_trusted_context.sql",),
        ("006_shadow.sql",),
        ("007_suggestions.sql",),
        ("008_auto.sql",),
        ("009_observed.sql",),
        ("010_user_history.sql",),
    ]


@needs_db
async def test_schema_matches_spec(empty_db: None) -> None:
    async with await _connect() as conn:
        await migrate(conn)
        cols = await (
            await conn.execute(
                "SELECT table_name, column_name, data_type, is_nullable"
                " FROM information_schema.columns WHERE table_name IN ('runs', 'calls')"
            )
        ).fetchall()
        constraints = await (
            await conn.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
                " WHERE conrelid = 'calls'::regclass AND contype IN ('u', 'c')"
            )
        ).fetchall()
        index = await (
            await conn.execute("SELECT indexdef FROM pg_indexes WHERE indexname = 'calls_run_seq'")
        ).fetchone()
    by_col = {(t, c): (d, n) for t, c, d, n in cols}
    assert by_col[("runs", "run_id")] == ("text", "NO")
    assert by_col[("runs", "started_at")] == ("timestamp with time zone", "NO")
    for name in ("args", "violations", "result"):
        assert by_col[("calls", name)] == ("jsonb", "NO")
    assert by_col[("calls", "seq")] == ("integer", "NO")
    assert by_col[("calls", "idempotency_key")] == ("text", "YES")
    assert by_col[("calls", "reported_at")] == ("timestamp with time zone", "YES")
    defs = {d for (d,) in constraints}
    assert "UNIQUE (run_id, seq)" in defs
    assert "UNIQUE (run_id, idempotency_key)" in defs
    assert any("decision" in d and "require_approval" in d for d in defs)
    assert any("status" in d and "pending_approval" in d for d in defs)
    assert index is not None and "(run_id, seq)" in index[0]


@needs_db
async def test_concurrent_migrate_is_safe(empty_db: None) -> None:
    async with await _connect() as a, await _connect() as b:
        applied = await asyncio.gather(migrate(a), migrate(b))
    assert sorted(applied, key=len) == [
        [],
        [
            "001_init.sql",
            "002_approvals.sql",
            "003_feedback.sql",
            "004_policy_versions.sql",
            "005_trusted_context.sql",
            "006_shadow.sql",
            "007_suggestions.sql",
            "008_auto.sql",
            "009_observed.sql",
            "010_user_history.sql",
        ],
    ]


_INSERT = (
    "INSERT INTO calls (call_id, run_id, seq, tool, args, decision, policy_version, status,"
    " latency_us) VALUES (%s, 'r', %s, 't', '{}', 'require_approval', 'v', %s, 1)"
)


@needs_db
async def test_calls_accept_approved_and_denied_but_not_other_statuses(empty_db: None) -> None:
    async with await _connect() as conn:
        await migrate(conn)
        await conn.execute("INSERT INTO runs (run_id) VALUES ('r')")
        await conn.execute(_INSERT, ("c1", 1, "approved"))
        await conn.execute(_INSERT, ("c2", 2, "denied"))
        with pytest.raises(psycopg.errors.CheckViolation):
            await conn.execute(_INSERT, ("c3", 3, "bogus"))
        cols = await (
            await conn.execute(
                "SELECT column_name, data_type, is_nullable FROM information_schema.columns"
                " WHERE table_name = 'calls' AND column_name IN"
                " ('reviewer', 'review_reason', 'reviewed_at')"
            )
        ).fetchall()
    assert sorted(cols) == [
        ("review_reason", "text", "YES"),
        ("reviewed_at", "timestamp with time zone", "YES"),
        ("reviewer", "text", "YES"),
    ]


@needs_db
async def test_pending_calls_have_a_partial_index(empty_db: None) -> None:
    async with await _connect() as conn:
        await migrate(conn)
        row = await (
            await conn.execute("SELECT indexdef FROM pg_indexes WHERE indexname = 'calls_pending'")
        ).fetchone()
    assert row is not None
    assert "(created_at, call_id)" in row[0] and "pending_approval" in row[0]
