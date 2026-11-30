"""Apply the SQL files in veto/state/migrations once each, in filename order (spec section 12)."""

from __future__ import annotations

from importlib import resources

import psycopg

MIGRATIONS_PACKAGE = "veto.state.migrations"
# Any constant works; it only has to be the same in every process that migrates.
_LOCK_KEY = 0x7665746F  # "veto"


def migration_files() -> list[tuple[str, str]]:
    """(filename, sql) for every migration, sorted by filename."""
    files = resources.files(MIGRATIONS_PACKAGE)
    return sorted(
        (f.name, f.read_text(encoding="utf-8")) for f in files.iterdir() if f.name.endswith(".sql")
    )


async def migrate(conn: psycopg.AsyncConnection) -> list[str]:
    """Apply pending migrations in one transaction and return their filenames.

    An advisory lock makes concurrent callers (several servers starting at once) wait,
    then find nothing left to do.
    """
    applied_now: list[str] = []
    async with conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(%s)", (_LOCK_KEY,))
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " filename text PRIMARY KEY,"
            " applied_at timestamptz NOT NULL DEFAULT now())"
        )
        cur = await conn.execute("SELECT filename FROM schema_migrations")
        done = {row[0] for row in await cur.fetchall()}
        for name, sql in migration_files():
            if name in done:
                continue
            # Migration files are our own package data, never user input.
            await conn.execute(sql)
            await conn.execute("INSERT INTO schema_migrations (filename) VALUES (%s)", (name,))
            applied_now.append(name)
    return applied_now
