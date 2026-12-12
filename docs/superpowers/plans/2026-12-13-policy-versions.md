# Versioned Rules Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** publish a rule set, check against it, roll back to an earlier one and check again, with no restart, on both stores, and with several servers on one Postgres picking up the change within seconds.

**Architecture:** every published rule set is stored whole and never edited (`policy_versions`); which one is live is the newest row of an append-only log (`policy_activations`). A `PolicyRuntime` owns the live `Engine`: publish compiles first, writes to the store, then swaps one reference, and each check reads that reference once, so it sees the old set or the new one, never a mix. With Postgres, a background poll makes other servers follow the store. Rules gain `locked: true`, which a learner may never change.

**Tech Stack:** Python, FastAPI, psycopg, CEL engine already in the repo, pytest (memory and Postgres through the shared `make_store` fixture), httpx for the CLI.

**Spec:** `future_plans.md` sections 4 and "Implementation order"; `docs/superpowers/plans/2026-12-10-learning-policies-roadmap.md` section 4.

## Global Constraints

- Every check is decided by CEL alone. Publishing changes which rules decide; nothing else does.
- A rule change never weakens a `block` rule to get a result; `locked` rules stay as a human wrote them unless a human publishes.
- The memory and Postgres stores behave the same. Every new store method gets a parity test.
- Fail closed: a rule set that does not compile, a stale parent, an unknown version or an empty rule set leaves the live rules exactly as they were.
- One branch, `feat/policy-versions`. `make lint typecheck test sdk-test` passes before every commit, and I read each result. No co-author trailers. Never merge; push only when asked.
- Local Postgres for the parity tests: `VETO_TEST_DATABASE_URL=postgresql://veto@127.0.0.1:54329/veto_test` (throwaway cluster; start it with `pg_ctl ... -o "-p 54329 -k /tmp"`; Docker may be off).
- Append a PROGRESS.md log entry at the end.

## Review Focus

Most likely first. Each has its test in the named task.

1. A publish that fails halfway: bad CEL, an empty rule set, a duplicate id or invalid YAML must store nothing and leave the live version alone (Tasks 1, 3).
2. Two admins publishing on the same parent at once: exactly one new version and one 409, on both stores (Task 2).
3. A check that straddles a publish: the decision and the `policy_version` it reports must come from the same rule set (Task 3).
4. A server that cannot compile the version another server activated (version skew, a corrupt row): keep serving the current rules, log it, retry, never crash or serve a half set (Task 3).
5. A restart after a rollback: the store wins over the files on disk, with a warning that they differ, so a rollback is not silently undone (Task 3).
6. A learner publishing over a `locked` rule: refused; a human doing it is allowed and the response and diff say so (Tasks 1, 3).
7. Hostile publish bodies: YAML bombs and duplicate keys, huge text, ids that look like paths or contain `:` and `/` in the URL, and the same content published twice (Tasks 1, 3).

## Decisions this plan makes (please check)

- **D-037 version identity and content.** A version's id is the hash the loader already computes (`sha256:` plus 12 hex): for the starter files it is the same id `veto validate` prints; for a published text it is the hash of that text. The stored content is the canonical YAML of the rule set (`dump_policies`), and loading it back must give the same rules. Publishing text whose id already exists reuses that version (it becomes the active one again) and never overwrites it.
- **D-038 the store is the source of truth once it has an active version.** On start, `veto serve` loads `--policies` as before. If the store has no active version, the files are published as the first version (author `seed`). If it has one, the store's version is served and a warning says the files on disk differ, so a restart never undoes a rollback or another admin's publish. To change rules you publish; editing files and restarting changes nothing once a store holds a version. The memory store forgets everything on restart, so it always starts from the files.
- **D-039 optimistic publish and rollback.** `POST /v1/policies` takes the rule set as YAML text, an `author` (recorded as typed, like the reviewer in D-027), and the `parent` version it was based on. A stale parent is a 409 and nothing changes. `POST /v1/policies/{version}/activate` takes an optional `expected_active` with the same rule. The CLI's `--parent` defaults to the version that is active right now (and says which), so a single admin needs no flag, and a second admin who wants the protection passes the version they started from.
- **D-040 other servers follow by polling.** Every `VETO_POLICY_POLL` (default `3s`; `0` turns it off) each server reads the store's active version and, if it differs from its own, compiles and swaps. A version that does not compile is logged and skipped until the active version changes. LISTEN/NOTIFY is not used: polling needs no extra connection and is enough for "within a few seconds".
- **Locked rules.** `locked: true` is an optional rule key. `locked_changes(old, new)` lists locked rules that a new set removes or alters. The runtime's `publish(..., actor="learner")` refuses any such change; `actor="human"` (what the admin API uses) allows it, and the response lists `locked_changed` while `veto policies diff` marks them. No learner exists yet (feature 7 uses this).
- **Empty rule sets are refused.** A set with no rules would allow every call; an admin who wants that can say so with an explicit rule.
- **Not in this plan:** per-admin identity for `author`, version labels or messages, deleting versions (immutability is the point), LISTEN/NOTIFY.

## File Structure

| File | Responsibility |
|---|---|
| `src/veto/policy/models.py`, `loader.py`, `dump.py` | `locked` on `Policy`; `parse_policies(text, name)`; `dump_policies` writes `locked` |
| `src/veto/policy/diff.py` (new) | `diff_policies`, `locked_changes`, `RuleChange` |
| `src/veto/state/migrations/004_policy_versions.sql` (new) | `policy_versions`, `policy_activations` |
| `src/veto/state/base.py`, `memory.py`, `postgres.py`, `tests/api/fake_store.py` | `PolicyVersion` type and the store methods |
| `src/veto/api/runtime.py` (new) | `PolicyRuntime`: live engine, seed, publish, activate, refresh |
| `src/veto/api/app.py`, `models.py` | uses the runtime; `POST /v1/policies`, `GET /v1/policies/versions`, `GET /v1/policies/{version}`, `POST /v1/policies/{version}/activate`; poll task |
| `src/veto/policies_cli.py` (new), `src/veto/cli.py` | `veto policies list|diff|publish|rollback`; `VETO_POLICY_POLL` |
| `README.md`, `docs/DECISIONS.md`, `PROGRESS.md` | records |

---

### Task 1: Rules that can be locked, stored as text and diffed

**Files:**
- Modify: `src/veto/policy/models.py`, `loader.py`, `dump.py`, `__init__.py`
- Create: `src/veto/policy/diff.py`
- Test: `tests/policy/test_locked.py`, `tests/policy/test_diff.py`, `tests/policy/test_roundtrip.py` (new)

**Interfaces:**
- Produces: `Policy.locked: bool = False` (last field, default keeps every caller working); `parse_policies(text: str, name: str = "published") -> PolicySet` (same checks as a file, version computed as the loader does from `name` and the bytes; raises `PolicyError`); `dump_policies` writes `locked: true` only when set; `@dataclass(frozen=True) RuleChange(rule_id: str, kind: Literal["added","removed","changed"], fields: tuple[str, ...], locked: bool)`; `diff_policies(old: PolicySet, new: PolicySet) -> list[RuleChange]` (by rule id, order: removed, changed, added, each sorted by id; `fields` names what differs among `description, tools, effect, violation, message, on_error, locked`; `locked` is true if the old rule was locked); `locked_changes(old: PolicySet, new: PolicySet) -> list[str]` (ids of locked old rules that are removed or changed in any field, including un-locking).

- [ ] **Step 1: Failing tests.** `locked: true` loads and defaults to false; a non-boolean `locked` is a `PolicyError` naming the rule. `parse_policies` gives the same rules and the same version as `load_policies` on a file with the same bytes and name; invalid YAML, duplicate keys, a non-mapping and an unknown key are `PolicyError`; text over 1 MiB is refused. Round trip: for `policies/starter.yaml`, `testdata/fixtures/doctor/planted.yaml` and a set with `locked`, `on_error: ignore` and a multi-line violation, `parse_policies(dump_policies(p.policies))` has equal rules (ignoring `source`). `diff_policies`: identical sets give `[]`; an added rule, a removed rule, a changed `effect` and a changed `violation` each give one `RuleChange` with the right `fields`; `locked` is set only for a locked old rule. `locked_changes`: removing, altering and un-locking a locked rule are listed; altering an unlocked rule, adding a rule and leaving a locked rule alone are not.
- [ ] **Step 2:** `uv run pytest tests/policy -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the signatures above. `parse_policies` reuses the loader's file parsing on the text's bytes, so there is one set of checks.
- [ ] **Step 4:** same command. Expected: PASS.
- [ ] **Step 5: Gates and commit** `feat: locked rules, parse from text, and a rule-set diff`.

### Task 2: Versions in both stores

**Files:**
- Create: `src/veto/state/migrations/004_policy_versions.sql`
- Modify: `src/veto/state/base.py`, `memory.py`, `postgres.py`, `__init__.py`, `tests/api/fake_store.py`
- Test: `tests/state/test_store_contract.py` (append), `tests/state/test_migrate.py` (migration list), `tests/state/conftest.py` and `test_postgres_store.py` (truncate the new tables)

**Interfaces:**
- Produces: `@dataclass(frozen=True) PolicyVersion(version: str, content: str, author: str, parent: str | None, created_at: datetime)`. On the `Store` protocol: `publish_policy(pv: PolicyVersion, expected_active: str | None) -> PolicyVersion`; `activate_policy(version: str, expected_active: str | None, actor: str) -> PolicyVersion`; `get_active_policy() -> PolicyVersion | None`; `get_policy_version(version: str) -> PolicyVersion`; `list_policy_versions(limit: int = 100) -> list[PolicyVersion]` (newest first, ties by version) ; `list_activations(limit: int = 100) -> list[Activation]` with `Activation(version, previous, actor, at)`.
- Semantics: `publish_policy` inserts the version if its id is new (an existing id keeps its original row) and makes it active, in one step, but only if the active version equals `expected_active` (`None` means "nothing is active yet"); otherwise `ConflictError`. If the version is already the active one, nothing is written and the active row is returned. `activate_policy` raises `NotFoundError` for an unknown version and `ConflictError` on a stale `expected_active` (`None` means "do not check"); activating the active version writes nothing. Every real change appends one activation row.

- [ ] **Step 1: Failing contract tests** (both stores): the first publish with `expected_active=None` makes it active; a second `None` publish is `ConflictError`; publish with the right parent switches the active version and records parent, author and the clock's time; a stale parent is `ConflictError` and the active version, the version list and the activation log are unchanged; republishing the active version writes no row; publishing an older id again makes it active again without changing its stored content, author or time; `activate_policy` rolls back, records the actor, is `NotFoundError` for an unknown id, `ConflictError` for a stale `expected_active`, and is a no-op for the active version; `get_policy_version` and `list_policy_versions` return stored content byte for byte (including non-ASCII text and a trailing newline); two concurrent publishes on one parent (`asyncio.gather`) give one success, one `ConflictError`, and exactly one new version; list order is newest first; nothing in `calls` or `feedback` changes. **Postgres only:** a second `PostgresStore` instance sees the first one's active version straight away.
- [ ] **Step 2:** `uv run pytest tests/state -q` with the Postgres URL set. Expected: FAIL.
- [ ] **Step 3: Implement.** Migration: `policy_versions(version text primary key, content text not null, author text not null, parent text, created_at timestamptz not null)`; `policy_activations(activation_id bigserial primary key, version text not null references policy_versions(version), previous text, actor text not null, at timestamptz not null)` with an index on `(activation_id DESC)`. The active version is the newest activation row. Postgres takes `pg_advisory_xact_lock` on a constant key for publish and activate, so the compare-and-switch is one critical section across processes; memory uses one `asyncio.Lock`. `FakeStore` gets trivial in-memory versions of the new methods. The truncates and the migration list in the existing tests are updated.
- [ ] **Step 4:** same command. Expected: PASS, Postgres cases run.
- [ ] **Step 5: Gates and commit** `feat: store immutable rule-set versions and which one is active`.

### Task 3: The live runtime and the API

**Files:**
- Create: `src/veto/api/runtime.py`
- Modify: `src/veto/api/app.py`, `models.py`
- Test: `tests/api/test_runtime.py`, `tests/api/test_policy_versions.py` (new), `tests/api/test_multi_server.py` (new; Postgres)

**Interfaces:**
- Consumes: Tasks 1 and 2.
- Produces: `class PolicyRuntime(engine: Engine, store: Store, *, slow_eval_warn_ms: float = 50.0)` with `.engine` (the live engine); `async sync() -> None` (seed or follow the store, per D-038; safe to call often); `async publish(text: str, author: str, parent: str, *, actor: Literal["human","learner"] = "human") -> tuple[PolicyVersion, list[str]]` returning the version and the ids of locked rules it changed; `async activate(version: str, expected_active: str | None, actor: str) -> PolicyVersion`; `async refresh() -> bool` (one poll step; True if it swapped); `create_app(..., policy_poll_seconds: float = 3.0)`. Endpoints, all admin except the existing `GET /v1/policies`: `POST /v1/policies` body `{policies: str, author: str, parent: str}` answering `{version, parent, author, created_at, rules, locked_changed}`; `GET /v1/policies/versions` answering `{active, versions: [{version, parent, author, created_at, rules}]}`; `GET /v1/policies/{version}` answering the metadata plus `content`; `POST /v1/policies/{version}/activate` body `{actor: str, expected_active?: str}`.

- [ ] **Step 1: Failing tests.** Runtime and API on the real engine, over HTTP with `MemoryStore`: publish a rule set that blocks a tool, check it (blocked, response `policy_version` is the new id), roll back with `activate`, check again (allowed, the old id), with no restart (the done-when line); `GET /v1/policies` reflects the live set after each step; a bad CEL expression, an empty set, a duplicate id, invalid YAML, a non-string body and text over the body limit are 400 and leave the active version, the version list and the engine unchanged; a stale `parent` is 409 and changes nothing; two concurrent publishes on one parent give one 200 and one 409; publishing a set whose id already exists is a 200 that reactivates it; an unknown version in `activate` is 404; ids containing `:` work in the path and an id with `/` or `..` is a 404, not a traversal; the admin routes need the token (401, and 503 when none is configured) while `GET /v1/policies` stays open; `sync()` seeds an empty store with the starting engine's rules as author `seed` and is idempotent; with a store that already holds a different active version, `sync()` swaps to it and logs a warning that the files differ (restart after rollback); a check in flight when a publish lands reports a `policy_version` that matches the rules that decided it (a decide callback that awaits while `publish` runs, asserting that a call blocked by the new rule never carries the old id and the reverse); `publish(..., actor="learner")` that removes or changes a locked rule raises and stores nothing, while `actor="human"` succeeds and returns the locked ids, and the API response lists them. **Multi-server (Postgres):** two `PolicyRuntime`s on two `PostgresStore`s; a publish through one is visible to the other after `refresh()` and it then decides differently; a rollback is followed the same way; a stored version whose content does not compile (inserted by hand) makes `refresh()` return False, keep the old engine, and not raise, and a later good activation is followed; `refresh()` with no change returns False and does nothing.
- [ ] **Step 2:** `uv run pytest tests/api -q` with the Postgres URL set. Expected: FAIL.
- [ ] **Step 3: Implement.** `check` reads `runtime.engine` once at the top and uses that object in `decide`. `publish`: `parse_policies` then `Engine.from_policy_set` (any `PolicyError` becomes `ApiError(400, "invalid_policies", message)` with the file position stripped to the rule id and reason), refuse an empty set, `locked_changes` against the current set when `actor="learner"`, then `store.publish_policy(PolicyVersion(version=ps.version, content=dump_policies(ps.policies), ...), expected_active=parent)`, then swap `self.engine` to the new engine (built before the store write, so a compile failure never reaches the store). `refresh` rebuilds the engine from the stored content with the stored id as the set's version, remembers the last id that failed to compile so it does not retry it every tick, and swaps only on success. `create_app` starts the poll as a task in `lifespan` (cancelled on shutdown) when `policy_poll_seconds > 0`, and calls `sync()` there and at the start of each policy endpoint. Never log rule text, only ids and versions.
- [ ] **Step 4:** same command. Expected: PASS.
- [ ] **Step 5: Gates and commit** `feat: publish and roll back rules without a restart`.

### Task 4: `veto policies` and serve wiring

**Files:**
- Create: `src/veto/policies_cli.py`
- Modify: `src/veto/cli.py`
- Test: `tests/test_cli_policies.py` (new), `tests/test_cli.py` and `tests/test_serve.py` (updates)

**Interfaces:**
- Consumes: Task 3's endpoints and `diff_policies`, `parse_policies`.
- Produces: `veto policies list|diff|publish|rollback` over HTTP with `--url` and `VETO_ADMIN_TOKEN` as the other admin commands: `list` prints `* <version>  <author>  <created_at>  <n> rules` (the active one starred, newest first); `diff A [B]` fetches both (B defaults to the active version) and prints one line per rule change with `[LOCKED]` on locked ones, or `no differences`; `publish PATH [--author NAME] [--parent VERSION]` loads PATH (file or directory) locally first, sends the canonical YAML, defaults `--author` to the OS user and `--parent` to the version active now (printing `publishing over <version>`), and prints the new version and any locked rules it changed; `rollback VERSION [--actor NAME]`. `veto serve` reads `VETO_POLICY_POLL` (a duration such as `3s`; `0` disables) into `policy_poll_seconds`; a bad value exits 2 naming it.

- [ ] **Step 1: Failing tests** (`httpx.MockTransport`, as the other admin CLI tests): `list` formatting and "no versions"; `diff` output for added, removed, changed and locked, and `no differences`; `diff` with an unknown version prints the server's 404 and exits 1; `publish` sends `{policies, author, parent}` with the canonical YAML of the given path, defaults the parent from a `GET /v1/policies/versions` it makes first, and an explicit `--parent` skips that call; a local compile or YAML error exits 2 before any POST; a 409 prints the server's message and exits 1; `publish` of a directory works; `rollback` posts to the activate route; a missing admin token exits 2 without a request; `veto serve` with `VETO_POLICY_POLL=abc` exits 2 naming the variable, and `serve` passes the parsed value to `create_app` (`tests/test_cli.py`). A subprocess serve test in `test_serve.py`: start `veto serve`, publish a blocking rule over HTTP, check it, roll back, check again.
- [ ] **Step 2:** `uv run pytest tests/test_cli_policies.py tests/test_cli.py tests/test_serve.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Reuse `approvals_cli._json` and `_transport` for HTTP like `feedback_cli` does. Local validation in `publish` uses `load_policies(PATH)` plus `Engine.from_policy_set`, so a bad rule never leaves the machine.
- [ ] **Step 4:** same command. Expected: PASS.
- [ ] **Step 5: Gates and commit** `feat: veto policies list, diff, publish and rollback`.

### Task 5: Docs and the end-to-end check

**Files:**
- Modify: `README.md`, `docs/DECISIONS.md`, `PROGRESS.md`
- Test: `tests/test_done_when_versions.py`

- [ ] **Step 1: Failing test** pinning the done-when line on both stores through a real `create_app`: publish, check, roll back, check again give the expected decisions and versions with no restart; plus on Postgres, a second app on the same database follows after `refresh()`.
- [ ] **Step 2:** `uv run pytest tests/test_done_when_versions.py -q`. Expected: passes at once if Tasks 1 to 4 did their jobs; note in the ledger which task already proved each line.
- [ ] **Step 3: Docs.** `DECISIONS.md` D-037 to D-040 with costs. README: a "Rule versions" section with the four commands and one real output each. PROGRESS: Current state and a log entry with numbers from this session.
- [ ] **Step 4: Run the real thing and read it:** two `veto serve` processes on the throwaway Postgres on two ports; publish a blocking rule through one, check on both within the poll interval, roll back through the other, check on both; restart one server with the old files and show it still serves the rolled-back version with the warning; plus `make replay`.
- [ ] **Step 5: Gates and commit** `docs: rule versions decisions, README and progress`.

## Self-review

- Roadmap section 4 items: 1 (immutable versions with hash, author, time, parent) is Task 2; 2 (compile first, swap in one step, stale parent 409) is Tasks 2 and 3; 3 (rollback endpoint and `veto policies list|diff|publish|rollback`) is Tasks 3 and 4; 4 (other servers pick it up within seconds) is Task 3 `refresh` and the poll, checked in Task 5; 5 (locked rules, diff shows it) is Tasks 1 and 3.
- Differences from the roadmap, all in "Decisions this plan makes": polling instead of LISTEN/NOTIFY; the store beats the files after the first version; version ids are the loader's hash, not a counter; a publish carries the rule set as YAML text.
- Names used across tasks: `Policy.locked`, `parse_policies`, `diff_policies`, `locked_changes`, `RuleChange`, `PolicyVersion`, `Activation`, `publish_policy`, `activate_policy`, `get_active_policy`, `get_policy_version`, `list_policy_versions`, `list_activations`, `PolicyRuntime`, `policy_poll_seconds`.
- Not here: shadow testing (feature 6, which uses versions), suggestions (feature 7), automatic activation (feature 8), per-admin identity.
