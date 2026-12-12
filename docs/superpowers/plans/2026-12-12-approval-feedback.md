# Admin Intent and Feedback Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** every approve or deny says what it means (`this_call`, `category` with conditions, or `suggest`) and is kept as redacted, persistent feedback that later features can learn from. A bare yes or no is refused.

**Architecture:** a new pure module `veto/feedback.py` (scope, conditions, redaction, the feedback types). The API builds one `FeedbackEntry` per decision, with redacted args, and passes it to `Store.decide_approval`, which writes the status change and the feedback row in one step (one transaction in Postgres, under the run lock in memory). A new `feedback` table (migration `003`) has no foreign key to `calls`, so it is separate from run history. Read it with `GET /v1/feedback` and `veto feedback list`; delete old rows with `veto feedback purge`.

**Tech Stack:** Python, FastAPI, psycopg, pytest (memory and Postgres stores through the shared `make_store` fixture), httpx for the CLI.

**Spec:** `future_plans.md` section 1; `docs/superpowers/plans/2026-12-10-learning-policies-roadmap.md` section 3.

## Global Constraints

- Every check is decided by CEL alone. Feedback is stored for later features and changes no decision now.
- A tool that ran successfully is never counted as approval. Only an admin decision writes feedback (roadmap section 3, rule 5).
- The memory and Postgres stores behave the same. Every new store method gets a parity test.
- Fail closed: a decision whose intent is missing or invalid changes nothing, and the call stays `pending_approval`.
- One branch, `feat/approval-feedback`. `make lint typecheck test sdk-test` passes before every commit, and I read each result. No co-author trailers. Never merge; push only when asked.
- Local Postgres for the parity tests: `VETO_TEST_DATABASE_URL=postgresql://veto@127.0.0.1:54329/veto_test` (a throwaway cluster; Docker may be off).
- Append a PROGRESS.md log entry at the end.

## Review Focus

Most likely first. Each has its test in the named task.

1. A redacted value that still reaches storage: nested keys, keys inside lists, a path that does not exist, a redact path that is also a condition name. The stored row is read back (and, on Postgres, dumped as text) and must not contain the secret (Tasks 1, 2).
2. A `category` whose conditions the call itself does not meet (amount above the stated ceiling, a different agent): refused with 422, nothing stored, call still held (Task 3).
3. Two admins deciding one call at once, and one admin deciding twice: one winner, exactly one feedback row, the loser gets 409 (Task 2, both stores).
4. A feedback write that fails after the status change would leave a decided call with no feedback: both happen or neither (Task 2, Postgres).
5. Hostile intent bodies: unknown scope, `conditions` on `this_call`, an empty `category`, NaN or huge numbers, booleans as numbers, hundreds of conditions, odd argument names (Task 1, Task 3).
6. `veto feedback purge` deletes only feedback older than the cutoff and never touches calls (Task 2, Task 4).

## Decisions this plan makes (please check)

- **D-034 intent is mandatory, and `category` needs conditions.** `scope` is `this_call`, `category` or `suggest`, with no default. `category` needs at least one condition, so it can never mean "everything this tool does". The conditions are: `arg_max` (numeric ceilings per argument), `arg_equals` (exact scalar values per argument), and `agent_id`. The tool is always the call's own tool. The call being decided must satisfy its own conditions, otherwise the request is refused: an admin cannot describe a category the call is not in. `this_call` and `suggest` take no conditions.
- **D-035 feedback is its own table, written with the decision.** Columns: `feedback_id`, `call_id` (unique, no foreign key), `run_id`, `agent_id`, `tool`, `args` (redacted), `policy_version`, `violations`, `outcome`, `reviewer`, `reason`, `scope`, `conditions`, `learnable`, `created_at`. `learnable` is false for `this_call` and true otherwise. The row is written in the same transaction as the status change. The `calls` table is not redacted: the engine needs real arguments to decide. Feedback is where copies of arguments multiply, so redaction applies there.
- **D-036 redaction and retention.** `VETO_FEEDBACK_REDACT` is a comma-separated list of dotted paths into the arguments (`card.number,customer.email`). A path through a list applies to every element. A matching key is removed before the row is built, not blanked. The `reason` text is not scanned: tell admins not to put secrets in it. Retention is `veto feedback purge --older-than-days N` (or `VETO_FEEDBACK_RETENTION_DAYS`), run from cron; there is no background job inside the server.
- **Store contract:** `decide_approval(call_id, outcome, reviewer, reason, feedback: FeedbackEntry | None = None)`. The API always passes one. `None` exists so the store stays usable for callers that predate this feature, and writes no row. Costs: a store caller can still skip feedback; the HTTP API cannot.
- **Breaking change, on purpose:** `POST /v1/calls/{id}/approve|deny` now needs `scope`, and `veto approvals approve|deny` needs `--scope`. The SDK never calls these endpoints, so veto-guard is unchanged and nothing needs publishing.

## File Structure

| File | Responsibility |
|---|---|
| `src/veto/feedback.py` (new) | `Scope`, `Conditions`, `parse_conditions`, `conditions_hold`, `parse_redact_paths`, `redact_args`, `FeedbackEntry`, `FeedbackRecord` |
| `src/veto/state/migrations/003_feedback.sql` (new) | the table and its indexes |
| `src/veto/state/base.py`, `memory.py`, `postgres.py`, `tests/api/fake_store.py` | `decide_approval(..., feedback)`, `list_feedback`, `purge_feedback` |
| `src/veto/api/models.py`, `app.py` | intent in the request, `GET /v1/feedback`, `feedback_redact` option |
| `src/veto/cli.py` | `VETO_FEEDBACK_REDACT` into `create_app`; registers `feedback` |
| `src/veto/approvals_cli.py` | `--scope`, `--max`, `--equals`, `--agent` |
| `src/veto/feedback_cli.py` (new) | `veto feedback list` and `veto feedback purge` |
| `sim/chat.py`, `README.md`, `docs/DECISIONS.md`, `PROGRESS.md` | the hint text and records |

---

### Task 1: The feedback module (pure code)

**Files:**
- Create: `src/veto/feedback.py`
- Test: `tests/test_feedback.py`

**Interfaces:**
- Produces: `Scope = Literal["this_call", "category", "suggest"]`; `@dataclass(frozen=True) Conditions(arg_max: dict[str, float], arg_equals: dict[str, str | int | float | bool], agent_id: str | None)` with `.empty` and `.to_json() -> dict[str, Any]`; `parse_conditions(raw: object) -> Conditions` raises `ValueError` with a message that names the problem; `conditions_hold(c: Conditions, args: dict[str, Any], agent_id: str) -> str | None` returns `None` when the call satisfies them, else a sentence saying which one it breaks; `parse_redact_paths(text: str | None) -> tuple[str, ...]`; `redact_args(args: dict[str, Any], paths: Sequence[str]) -> dict[str, Any]` (returns a copy); `@dataclass(frozen=True) FeedbackEntry(call_id, run_id, agent_id, tool, args, policy_version, violations: list[dict[str, Any]], outcome: Literal["approved","denied"], reviewer, reason, scope: Scope, conditions: Conditions)` with `.learnable`; `FeedbackRecord` = `FeedbackEntry` fields plus `feedback_id: str`, `created_at: datetime`.

- [ ] **Step 1: Failing tests.** `redact_args`: removes a top-level key, a nested key, a key in every element of a list of objects, ignores a path that does not exist, leaves the input unmodified, and keeps unrelated keys; a path through a non-object is ignored. `parse_redact_paths`: splits on commas, strips spaces, drops empties, rejects a path with an empty segment or over 200 characters. `parse_conditions`: accepts `{"arg_max": {"amount": 500}}`, `{"arg_equals": {"reason": "damaged"}}`, `{"agent_id": "bot"}` and combinations; rejects (ValueError) an unknown key, a bool or NaN or infinity or a number over 1e15 as a ceiling, a non-scalar `arg_equals` value, an argument name that is not `[A-Za-z_][A-Za-z0-9_]{0,63}`, more than 10 entries in either map, a string over 200 characters, an `agent_id` over 128 characters or an empty one, and a non-object. `conditions_hold`: passes when the amount is at or under the ceiling (equal passes), fails with a sentence naming `amount` when above, fails when the argument is missing or is a string, fails on a different `agent_id`, fails on a different `arg_equals` value, and `True` does not equal `1`.
- [ ] **Step 2:** `uv run pytest tests/test_feedback.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** the signatures above in `src/veto/feedback.py`. `redact_args` walks a deep copy; recursion depth is bounded by the 100-level JSON limit the API already enforces, so no extra guard.
- [ ] **Step 4:** same command. Expected: PASS.
- [ ] **Step 5: Gates and commit** `feat: feedback scope, conditions and redaction`.

### Task 2: Store feedback in both stores

**Files:**
- Create: `src/veto/state/migrations/003_feedback.sql`
- Modify: `src/veto/state/base.py`, `memory.py`, `postgres.py`, `tests/api/fake_store.py`
- Test: `tests/state/test_store_contract.py` (append), `tests/state/test_migrate.py` (the expected migration list)

**Interfaces:**
- Consumes: `FeedbackEntry`, `FeedbackRecord` (Task 1).
- Produces on the `Store` protocol: `decide_approval(call_id, outcome, reviewer, reason, feedback: FeedbackEntry | None = None) -> CallRecord`; `list_feedback(*, tool: str | None = None, scope: str | None = None, limit: int = 100) -> list[FeedbackRecord]` (newest first, ties by `feedback_id`); `purge_feedback(before: datetime) -> int` (rows with `created_at < before`, returns the count).

- [ ] **Step 1: Failing contract tests** (run on both stores through `make_store`): each of the three scopes round-trips through `decide_approval` and `list_feedback` with every field equal, including `conditions`, `learnable` (false for `this_call`, true otherwise) and the injected clock's `created_at`; a decision without `feedback` writes no row; a second decision on the same call raises `ConflictError` and leaves one row; two concurrent decisions (`asyncio.gather`) give one success, one `ConflictError`, one row; `list_feedback` filters by tool and by scope and honors `limit`; `report_result` on an allowed call and on an approved call writes no feedback (rule 5); `purge_feedback` with a cutoff between two rows deletes only the older one and returns 1, and a `calls` listing is unchanged; a feedback row survives after its run's calls are listed again (nothing links them). **Postgres only:** after a decision, `SELECT row_to_json(f)::text FROM feedback f` contains the redacted entry's text and not a secret that the test left out of `args`; a feedback row inserted by hand with the same `call_id` makes `decide_approval` raise and the call is still `pending_approval` (both or neither). `test_migrate.py` expects `003_feedback.sql`.
- [ ] **Step 2:** `uv run pytest tests/state -q` with the Postgres URL set. Expected: FAIL.
- [ ] **Step 3: Implement.** Migration: table `feedback` with `feedback_id text primary key`, `call_id text not null unique`, and the columns in D-035; `check (scope in (...))`, `check (outcome in ('approved','denied'))`, index on `(created_at, feedback_id)` and on `(tool, created_at)`. `args`, `violations`, `conditions` are `jsonb`. `feedback_id` comes from the generator the stores already use for call ids. In Postgres, the insert runs inside the same `conn.transaction()` as the status update, after `check_pending`. In memory, the row is appended under the run lock after the status change succeeds, built before the change so a construction error cannot leave a half-decision. Update `FakeStore` to accept and ignore the new parameter and implement the two new methods trivially.
- [ ] **Step 4:** same command. Expected: PASS, with the Postgres cases run, not skipped.
- [ ] **Step 5: Gates and commit** `feat: store feedback with each approval decision`.

### Task 3: Intent in the API, and `GET /v1/feedback`

**Files:**
- Modify: `src/veto/api/models.py`, `src/veto/api/app.py`
- Test: `tests/api/test_feedback.py` (new), `tests/api/test_approvals.py` (add `scope` to the existing requests)

**Interfaces:**
- Consumes: Tasks 1 and 2. 
- Produces: `ApprovalDecisionRequest` gains `scope: Literal["this_call","category","suggest"]` (required) and `conditions: dict[str, Any] | None`; `create_app(..., feedback_redact: Sequence[str] = ())`; `GET /v1/feedback?tool=&scope=&limit=` (admin) answering `{"feedback": [ {feedback_id, call_id, run_id, agent_id, tool, args, policy_version, violations, outcome, reviewer, reason, scope, conditions, learnable, created_at} ]}`.

- [ ] **Step 1: Failing tests** over HTTP with the real engine and `MemoryStore`: a body without `scope` is 422 and the call is still `pending_approval`; each of the three scopes returns 200 and appears in `GET /v1/feedback` with the right `learnable`; an unknown scope, `conditions` with `this_call` or `suggest`, `category` with no conditions or `{}`, and a `category` whose conditions the call breaks (amount above `arg_max`, other `agent_id`, missing argument) each give 422 with a message naming the problem, store nothing, and leave the call held; a `category` the call satisfies stores the conditions as sent; with `feedback_redact=("card.number","items.sku")` a call carrying `card: {number, last4}` and `items: [{sku, qty}]` is stored without `number` and `sku`, and the response body of the approve call and of `GET /v1/feedback` contain neither secret; `GET /v1/feedback` without the token is 401, with no admin token configured 503, with `?scope=bogus` 422, `?tool=` and `?scope=` filter; a deny with `category` is stored with `outcome: denied`; deciding twice is 409 and one row remains; the feedback row carries the policy version and the violations the call was held for; an approved call that then reports `succeeded` adds no row.
- [ ] **Step 2:** `uv run pytest tests/api -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** In `decide`, after parsing the body: `get_call`, `get_run` (for `agent_id`), `parse_conditions` and `conditions_hold` for `category` (a `ValueError` becomes `ApiError(422, "invalid_intent", message)`), build the `FeedbackEntry` with `redact_args`, then `store.decide_approval(..., feedback=entry)`. Pydantic `extra="forbid"` stays. The log fields add `scope`. Never log args.
- [ ] **Step 4:** same command. Expected: PASS.
- [ ] **Step 5: Gates and commit** `feat: approve and deny must say what they mean`.

### Task 4: Wire it up: serve, `veto approvals`, `veto feedback`

**Files:**
- Create: `src/veto/feedback_cli.py`
- Modify: `src/veto/cli.py`, `src/veto/approvals_cli.py`, `sim/chat.py`
- Test: `tests/test_cli_approvals.py` (update), `tests/test_cli_feedback.py` (new), `tests/test_serve.py` (redact env)

**Interfaces:**
- Consumes: Task 3's endpoints.
- Produces: `veto approvals approve|deny CALL_ID --scope {this_call,category,suggest} [--max NAME=NUMBER ...] [--equals NAME=VALUE ...] [--agent ID] [--reviewer] [--reason]`; `veto feedback list [--tool] [--scope] [--limit]` (over HTTP, same `--url` and `VETO_ADMIN_TOKEN` as approvals); `veto feedback purge [--older-than-days N] [--database-url]` (direct to Postgres; N defaults to `VETO_FEEDBACK_RETENTION_DAYS`; neither given exits 2; a memory server has nothing to purge).

- [ ] **Step 1: Failing tests** (`httpx.MockTransport` for HTTP commands, as `test_cli_approvals.py` does): approve without `--scope` exits 2 from argparse; `--max amount=500 --equals reason=damaged --agent bot` send `{"scope":"category","conditions":{"arg_max":{"amount":500},"arg_equals":{"reason":"damaged"},"agent_id":"bot"}}`; `--max` and `--equals` without `--scope category` exit 2 before any request; `--max amount=abc` and a flag without `=` exit 2; a 422 prints the server's message and exits 1; `feedback list` prints one line per row (`feedback_id  outcome  scope  tool  reviewer  reason`) and "no feedback" when empty, and `--scope`/`--tool` reach the query string; `feedback purge` with `--older-than-days 30` against Postgres deletes a 40-day-old row and keeps a 10-day-old one and prints the count (skipped without `VETO_TEST_DATABASE_URL`); without a number or env it exits 2; `veto serve` passes `VETO_FEEDBACK_REDACT` through (parse errors exit 2 with the variable's name).
- [ ] **Step 2:** `uv run pytest tests/test_cli_approvals.py tests/test_cli_feedback.py tests/test_serve.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Reuse the HTTP helpers in `approvals_cli.py` (`_json`) for `feedback list` rather than copying them. Purge opens `PostgresStore` as doctor does and prints a driver-free error. `sim/chat.py` hint text becomes `veto approvals approve {call_id} --scope this_call`.
- [ ] **Step 4:** same command. Expected: PASS.
- [ ] **Step 5: Gates and commit** `feat: veto feedback list and purge, and scope flags on approvals`.

### Task 5: Docs and the end-to-end check

**Files:**
- Modify: `README.md`, `docs/DECISIONS.md`, `PROGRESS.md`
- Test: `tests/test_done_when_feedback.py`

- [ ] **Step 1: Failing test** pinning the three "done when" lines, run on both stores: each scope round-trips through a real `create_app`; with redaction configured the secret is absent from the stored row (`list_feedback`, and on Postgres the raw row text); a `this_call` row has `learnable` false and the other two true.
- [ ] **Step 2:** `uv run pytest tests/test_done_when_feedback.py -q`. Expected: passes at once if Tasks 1 to 4 did their jobs; say in the ledger which task already proved each line.
- [ ] **Step 3: Docs.** `DECISIONS.md` D-034 to D-036 with costs. README "Approvals" section: the `--scope` flags, a `feedback list` sample copied from a real run, redaction and purge, and the note that the `reason` is not redacted. PROGRESS: Current state and a log entry with numbers from this session.
- [ ] **Step 4: Run the real thing and read it:** a server with `VETO_ADMIN_TOKEN` and `VETO_FEEDBACK_REDACT` set against the throwaway Postgres, a held refund approved with `--scope category --max amount=500`, then `veto feedback list` and the raw row text, then `veto feedback purge`; plus `make replay`.
- [ ] **Step 5: Gates and commit** `docs: approval feedback decisions, README and progress`.

## Self-review

- Roadmap section 3 items: 1 (intent on every decision) is Tasks 1 and 3; 2 (feedback table with call, args, version, violations, reviewer, reason, scope, time) is Task 2; 3 (redaction, retention, purge) is Tasks 1, 2 and 4; 4 (read it) is Tasks 3 and 4; 5 (a successful tool is never approval) is a Task 2 contract test and a Task 3 API test.
- Differences from the roadmap, all in "Decisions this plan makes": `category` conditions are a fixed small vocabulary and must be satisfied by the call itself; purge is a CLI command to run from cron, not a server job; the `reason` text is not scanned.
- Names used across tasks: `Scope`, `Conditions`, `parse_conditions`, `conditions_hold`, `parse_redact_paths`, `redact_args`, `FeedbackEntry`, `FeedbackRecord`, `list_feedback`, `purge_feedback`, `feedback_redact`.
- Not here: turning feedback into rules (feature 7), versioned rules (feature 4), per-admin identity (the reviewer is still as typed, D-027).
