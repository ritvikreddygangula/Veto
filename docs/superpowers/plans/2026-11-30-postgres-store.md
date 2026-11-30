# Postgres Store Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Postgres-backed `Store` with the exact behavior of `MemoryStore`, selected with `veto serve --store postgres --database-url ...`, so runs survive restarts and several processes could share them.

**Architecture:**
- `veto/state/postgres.py` holds `PostgresStore` on a `psycopg_pool.AsyncConnectionPool`.
- `check` runs in one transaction: insert the run if missing, then lock it with `SELECT ... FOR UPDATE`, load its calls, run the sync `decide`, and insert with `seq = max+1`.
- Plain SQL migrations live in `veto/state/migrations/`, applied by `veto/state/migrate.py` under an advisory lock.
- The store contract test suite runs the same tests against both stores.

**Tech Stack:** psycopg 3 (`psycopg[binary]`), `psycopg_pool`, and Postgres 17 in Docker Compose.

**Spec:** `docs/BUILD_SPEC.md` sections 11, 12, 13 and Part 5. Roadmap: Part 5.

## Global Constraints

- Schema exactly as spec section 12. No ORM. Migrations are read with `importlib.resources`, and their filenames are recorded in `schema_migrations`.
- The pool's `max_size` is at least 10, so the 50-way concurrency test really overlaps in the database.
- Postgres tests run only when `VETO_TEST_DATABASE_URL` is set, and skip otherwise. CI sets it with a service container.
- Local database: `postgresql://veto:veto@127.0.0.1:5432/veto`, with a separate `veto_test` database for tests, because tests truncate tables. The password is a local dev default, not a secret.
- `--store` / `VETO_STORE` takes `memory` or `postgres`. `--database-url` / `VETO_DATABASE_URL` is required for postgres. A missing URL exits 2. An unreachable database at startup exits 1 with a clear message and no traceback.

## Review Focus

1. **Two processes and one run:** the row lock, not process memory, keeps `seq` contiguous. Test: two `PostgresStore` instances (two pools) run 25 checks each on the same run, and `seq` comes out exactly 1..50.
2. **jsonb round trips:** key order is lost, and `1e20` comes back as an int. Decisions must still match the memory store (`json_equal` already treats 1 and 1.0 as equal). Test: the same traces give the same decisions on both stores.
3. **A failed `decide` or insert rolls back:** no empty run is left behind, the same as the memory store.
4. **Database restart or outage while serving:** `/healthz` returns 503. A check returns 500 `internal` with no stack trace, and the server recovers once the database is back.
5. **The same idempotency key, concurrently:** exactly one record. `UNIQUE (run_id, idempotency_key)` is the backstop.

---

## Lanes (parallel, after one shared `chore` commit adding `psycopg[binary]` and `psycopg-pool`)

### Lane A (me): Compose, migrations runner, `001_init.sql`

- **Files:** `docker-compose.yml`, `docker/initdb/01-test-db.sql`, `src/veto/state/migrations/001_init.sql`, `src/veto/state/migrate.py`, `tests/state/test_migrate.py`, and `Makefile` (`db-up`, `db-down`, `test-pg`).
- **Produces:** `async def migrate(conn: psycopg.AsyncConnection) -> list[str]`, which returns the filenames it applied this call.
- **Tests** (skip without the URL):
  - `test_migrate_applies_once_and_records`: the second call returns `[]`.
  - `test_schema_matches_spec`: the columns, the two UNIQUE constraints, the CHECK constraints, and the `calls_run_seq` index.
  - `test_concurrent_migrate_is_safe`: two connections migrate at once, and the tables are created once.
  - `test_migrations_ship_in_package`: `importlib.resources` lists `001_init.sql`. This one always runs.

### Lane B (agent, worktree): store contract suite

- **Files:** `tests/state/conftest.py` (a `make_store` fixture parametrized `memory` / `postgres`) and `tests/state/test_store_contract.py`. Every behavior test moves out of `tests/state/test_memory_store.py`. Only memory-specific tests stay there: no per-check copy, and returning copies.
- **Interface** it codes against, implemented in Task 5.3:
  - `PostgresStore(database_url, *, clock=utc_now, min_size=1, max_size=10)`
  - `await store.open()` opens the pool and runs migrations.
  - `await store.close()`
- **The `make_store(clock=...)` fixture:**
  - **Memory:** builds a `MemoryStore`.
  - **Postgres:** skips without the URL, opens the store, runs `TRUNCATE calls, runs`, and closes the store at teardown.
- **Tests:** every existing behavior test, plus a 50-way concurrency test that runs on both stores.
- **Must pass** on memory now. On postgres it skips until Task 5.3 exists.

## Then in order

### Task 5.3: `PostgresStore`, `Store.open`, CLI wiring

- [ ] Add `async def open(self) -> None` to the `Store` protocol, as a no-op in `MemoryStore` and `FakeStore`. The app lifespan awaits `store.open()` before serving.
- [ ] `src/veto/state/postgres.py`:
  - Implement `check`, `report_result`, `get_run`, `ping` (`SELECT 1`) and `close`.
  - The clock is used for `started_at`, `created_at` and `reported_at`. Pass the clock values explicitly in SQL, never `now()`, so the stores behave the same.
  - Violations are stored as a jsonb list of dicts.
  - Store errors map to `NotFoundError` and `ConflictError` exactly as in the memory store.
- [ ] The contract suite passes on postgres (`make test-pg`), and so does Review Focus 1 (`tests/state/test_postgres_store.py`).
- [ ] CLI:
  - `--database-url` / `VETO_DATABASE_URL`
  - `--store postgres` builds a `PostgresStore`
  - an unknown store exits 2
  - a missing URL exits 2
  - an unreachable database exits 1 with `cannot connect to database`
  - Tests in `tests/test_cli_store.py`.
- [ ] Commits:
  - `feat: add the Postgres store`
  - `feat: serve with --store postgres`

### Task 5.4: CI, restart persistence, the same decisions on both stores

- [ ] CI: a `postgres:17` service with `veto_test` and `VETO_TEST_DATABASE_URL`, and the step `make test` (which now includes the postgres tests).
- [ ] `tests/test_serve_postgres.py` (integration, needs the URL). Start `veto serve --store postgres` and make a check, then SIGTERM and restart. `GET /v1/runs/{id}` must still show the call, and a refund after the earlier lookup must still be allowed.
- [ ] `tests/replay/test_store_parity.py`: replay `testdata/traces/handwritten` through each store's `check` and assert identical decisions per call. This needs a `replay` variant that accepts a store factory. Add the `store_factory` parameter to `replay()`, defaulting to `MemoryStore`.
- [ ] Database outage: stop answering by closing the pool. `/healthz` returns 503, and a check returns 500 `internal` with no traceback in the body.
- [ ] README: a "Postgres" section with `make db-up` and the `--store postgres` command, and a security note that args are stored raw.
- [ ] Commits:
  - `ci: run the store tests against Postgres`
  - `test: runs survive a server restart`
  - `test: both stores give the same decisions`
  - `docs: add Postgres quickstart`
