# Approvals that resolve: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a call held by `require_approval` can be approved or denied by an admin, and the agent's `@run.guard` tool then runs or raises.

**Architecture:** two new terminal-ish call statuses (`approved`, `denied`) stored with reviewer, reason and time, in both stores, behind `Store.decide_approval`. Admin endpoints sit behind one bearer token (`VETO_ADMIN_TOKEN`). The agent side polls a token-free status endpoint. The CEL decision path is untouched: a check is still decided by CEL alone.

**Tech Stack:** FastAPI, psycopg 3, pytest (+ the Postgres contract suite), httpx, argparse. The SDK stays httpx-only and sync.

**Spec:** `docs/superpowers/plans/2026-12-10-learning-policies-roadmap.md`, section 1 (items 1-8). Background: `future_plans.md` section "Implementation order" step 1.

## Global Constraints

- `/v1/check` is unchanged when `VETO_ADMIN_TOKEN` is unset. Admin endpoints then return 503.
- Memory and Postgres stores behave the same; every new store method gets a contract test that runs against both (`tests/state/test_store_contract.py`).
- Fail closed: a missing, wrong or expired approval leaves the call unrun.
- An approval covers one `call_id` with its stored args, nothing else. It is never a rule.
- Block rules are never touched. A `block` call can't be approved (409).
- `make lint typecheck test sdk-test` passes before every commit. No co-author trailer. Never merge, push only when asked.
- `veto-guard` must never import `veto` (enforced by ruff in `sdk/python/pyproject.toml`).
- Append a PROGRESS.md log entry at the end of the branch.

## Review Focus

Most likely first. Each line has its test in the named task.

1. Approving call A, then an identical second 250 refund B: B stays `pending_approval` and is not in `history` (Task 2, Task 4).
2. Two admins decide the same call at once: exactly one wins, the other gets 409, on both stores (Task 2).
3. The admin token leaks: wrong or malformed `Authorization` (empty, `Basic`, lower-case `bearer`, extra spaces) is 401; the token never appears in logs or error bodies; comparison is constant-time (Task 3).
4. Approving a `block`, `allow`, `succeeded` or unknown call: 409 or 404, never a state change (Task 2).
5. Webhook target down, slow or returning 500: the check still returns in time and nothing raises (Task 6).

## File Structure

| File | Responsibility |
|---|---|
| `src/veto/state/migrations/002_approvals.sql` (new) | allow `approved`/`denied`, add review columns |
| `src/veto/state/base.py`, `memory.py`, `postgres.py` | `decide_approval`, `list_pending`, `get_call`, review fields on `CallRecord` |
| `src/veto/api/admin.py` (new) | `require_admin` dependency: 503 / 401 / ok |
| `src/veto/api/app.py`, `models.py` | new routes, request and response shapes |
| `src/veto/api/notify.py` (new) | webhook payload and sender |
| `src/veto/cli.py`, `src/veto/approvals_cli.py` (new) | `veto approvals ...` (client code lives in its own file so `cli.py` stays small) |
| `sdk/python/veto_guard/*` | `Run.wait_for_approval`, guard option, `for_model()` wording |
| `sim/demo_agent.py`, `sim/chat.py` | demo wiring |
| `docs/DECISIONS.md`, `README.md`, `PROGRESS.md` | records |

## Decisions this plan makes (please check)

- **D-027 admin token.** One shared bearer token. `reviewer` in the body is self-declared, not proven, until per-admin auth exists. The record says so.
- **D-028 agent polling is token-free.** The SDK holds no admin token, so `GET /v1/calls/{call_id}` returns only `{call_id, status, reviewer_reason}` (no args, no reviewer name), like `/v1/check` today. A call id is a ULID, so it's guessable only with effort, but not secret. Closes with the future "API auth" item.
- **Approved call stays `decision: "require_approval"`** (the original verdict, for audit); only `status` changes. `attempts` keeps counting it, `history` includes it once approved.
- **An approved call reports its result like an allowed one** (`approved` then `succeeded`/`failed`). A `pending_approval` or `denied` call still can't report.
- **Webhook link** is the approve endpoint URL built from optional `VETO_PUBLIC_URL`; it can't approve by itself (needs POST + token), and is omitted when `VETO_PUBLIC_URL` is unset.

---

### Task 1: Migration 002 and the review fields

**Files:**
- Create: `src/veto/state/migrations/002_approvals.sql`
- Modify: `src/veto/state/base.py`, `tests/state/test_migrate.py`

**Interfaces:**
- Produces: `CallRecord` gains `reviewer: str | None = None`, `review_reason: str | None = None`, `reviewed_at: datetime | None = None` (defaults, so existing constructors work). `HISTORY_STATUSES` becomes `{"allowed","approved","succeeded","failed"}`.

- [ ] **Step 1: Write failing tests.** In `test_migrate.py`: applying all migrations returns `["001_init.sql","002_approvals.sql"]`; rerun returns `[]`; inserting a call with status `approved` and `denied` succeeds and status `bogus` still fails the CHECK. In `tests/state/test_base.py`: `run_state_from` puts an `approved` call in `history` and a `denied` or `pending_approval` call in `attempts` only. Update the two existing assertions that expect only `001_init.sql` (lines 17, 35, 38, 80).
- [ ] **Step 2:** Run `uv run pytest tests/state/test_base.py tests/state/test_migrate.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** `002_approvals.sql`: drop `calls_status_check`, re-add it with the two new statuses; `ADD COLUMN reviewer text, review_reason text, reviewed_at timestamptz` (all nullable). Add the fields and the history status in `base.py`.
- [ ] **Step 4:** Same command. Expected: PASS (Postgres cases run with `VETO_TEST_DATABASE_URL`; use `make db-up`).
- [ ] **Step 5: Gates and commit.** `make lint typecheck test sdk-test`, then `git commit -m "feat: migration 002 for approved and denied calls"`.

### Task 2: Store methods, both stores

**Files:**
- Modify: `src/veto/state/base.py` (Protocol + `StatusTransition` helpers), `memory.py`, `postgres.py`, `src/veto/state/__init__.py`, `tests/api/fake_store.py`
- Test: `tests/state/test_store_contract.py`

**Interfaces:**
- Produces on `Store`:
  - `async def decide_approval(self, call_id: str, outcome: Literal["approved","denied"], reviewer: str, reason: str) -> CallRecord` raises `NotFoundError` for an unknown id and `ConflictError("call is not pending approval")` unless status is `pending_approval`. Sets review fields from the store clock.
  - `async def list_pending(self, limit: int = 100) -> list[CallRecord]`: `pending_approval` calls, oldest `created_at` first (ties by `call_id`).
  - `async def get_call(self, call_id: str) -> CallRecord`, `NotFoundError` if unknown.
- Changes: `report_result` also accepts `status == "approved"` calls (decision `require_approval`). It still raises `ConflictError("call was not allowed")` for blocked, pending and denied calls (existing test keeps passing), and "result already reported" once reported.

- [ ] **Step 1: Write failing contract tests** (all via `make_store`, so both stores):
  - `test_approve_pending_call`: status `approved`, reviewer/reason/`reviewed_at` set, `decision` still `require_approval`, `get_run` shows the same.
  - `test_deny_pending_call`: status `denied`, not in `history` of the next check (capture via `_capture`).
  - `test_approved_call_joins_history`: after approval the next check's `history` contains it, status `approved`.
  - `test_approval_is_bound_to_one_call`: two identical `require_approval` calls in one run; approve the first; the second is still `pending_approval` and absent from `history`.
  - `test_decide_twice_conflicts`, `test_decide_blocked_allowed_succeeded_conflicts` (block, allow, reported-succeeded), `test_decide_unknown_is_not_found`.
  - `test_concurrent_decisions_one_wins`: `asyncio.gather` of approve and deny; exactly one result, the other `ConflictError`; stored status matches the winner.
  - `test_approved_call_can_report_result`; `test_denied_call_cannot_report` (`call was not allowed`).
  - `test_list_pending_oldest_first`: three pending across two runs plus one blocked and one approved; only the pending, ordered, `limit` respected.
  - `test_get_call`: returns the record; unknown is `NotFoundError`.
- [ ] **Step 2:** `uv run pytest tests/state -q`. Expected: FAIL (methods missing).
- [ ] **Step 3: Implement.** Memory: take the run's lock (via `_call_run`), replace the record. Postgres: look up the call's `run_id`, lock the run row (`_lock_run`, the same lock `check` takes, so a deciding approval and a concurrent check on that run serialize), then `SELECT ... FOR UPDATE` the call, check status, `UPDATE`. Also include the three review columns in `_CALL_COLUMNS`/`_record` and the INSERT (None on insert). Update `FakeStore` in `tests/api/fake_store.py` with the same three methods.
- [ ] **Step 4:** `uv run pytest tests/state -q` (with `VETO_TEST_DATABASE_URL`). Expected: PASS on `memory` and `postgres`.
- [ ] **Step 5: Gates and commit** `feat: approve or deny a held call in both stores`.

### Task 3: Admin auth

**Files:**
- Create: `src/veto/api/admin.py`
- Modify: `src/veto/api/app.py` (`create_app(..., admin_token: str | None = None)`), `tests/api/conftest.py`
- Test: `tests/api/test_admin_auth.py` (new)

**Interfaces:**
- Produces: `def make_admin_guard(token: str | None) -> Callable[[Request], None]`, used as `Depends(...)` on admin routes. Empty-string token counts as unset.

- [ ] **Step 1: Failing tests** against a temporary route-free probe: use the real admin routes from Task 4 later; here test the dependency with a tiny app. Cases: token unset gives 503 `{"error":{"code":"admin_disabled",...}}`; header missing, `Basic x`, `bearer <token>` (wrong case), `Bearer` with no value, `Bearer <wrong>`, `Bearer <token> ` with trailing junk → 401 `unauthorized` with `WWW-Authenticate: Bearer`; correct → 200. The token never appears in the response body or in any `veto.access` log record (use `caplog`). `/v1/check`, `/healthz`, `/v1/runs/{id}` are open with the token unset and set.
- [ ] **Step 2:** `uv run pytest tests/api/test_admin_auth.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** with `hmac.compare_digest` on UTF-8 bytes; raise `ApiError(503, "admin_disabled", ...)` / `ApiError(401, "unauthorized", ...)`. Add 401 and 503 to the status-to-code map in `errors.py` for non-ApiError paths.
- [ ] **Step 4:** Same command. Expected: PASS.
- [ ] **Step 5: Gates and commit** `feat: bearer token for admin endpoints`.

### Task 4: Admin and agent endpoints

**Files:**
- Modify: `src/veto/api/app.py`, `src/veto/api/models.py`
- Test: `tests/api/test_approvals.py` (new), `tests/api/test_with_memory_store.py`

**Interfaces:**
- Consumes: Task 2 store methods, Task 3 guard.
- Produces (routes):
  - `GET /v1/approvals?limit=` (admin) → `{"approvals":[{call_id, run_id, tool, args, violations, created_at}]}`; `limit` 1-500 default 100, bad value is 400.
  - `POST /v1/calls/{call_id}/approve` and `/deny` (admin), body `ApprovalDecisionRequest{reviewer: str (1..128), reason: str = "" (max 1000)}`, `extra="forbid"`; 200 with `call_json(record)`.
  - `GET /v1/calls/{call_id}` (no auth) → `{call_id, status, reason}`, where `reason` is the reviewer's text once decided, else `null`.
  - `run_json`/`call_json` gain `reviewer`, `review_reason`, `reviewed_at` (null until decided).

- [ ] **Step 1: Failing tests (FakeStore for shapes and auth, MemoryStore for behavior):** list is 401/503 without a valid token; list order; approve then `GET /v1/runs/{id}` shows status and reviewer; approve twice 409; deny after approve 409; approve a blocked call 409; unknown id 404; empty `reviewer` 400; unknown body field 400; the end-to-end of Review Focus 1 through HTTP (two identical refunds of 250 via `/v1/check`, approve one, the other still shows `pending_approval`, and a third check's `history` count excludes it); the agent status route returns no `args`; the approved call can `POST .../result`.
- [ ] **Step 2:** `uv run pytest tests/api -q`. Expected: FAIL.
- [ ] **Step 3: Implement** routes with `store_errors()` and `parse_body`. Access-log `log_fields` for decisions: `run_id`, `call_id`, `outcome` (never the reason or reviewer).
- [ ] **Step 4:** Same command. Expected: PASS.
- [ ] **Step 5: Gates and commit** `feat: approvals endpoints`.

### Task 5: SDK resume (`veto-guard` 0.3.0)

**Files:**
- Modify: `sdk/python/veto_guard/client.py`, `guard.py`, `errors.py`, `__init__.py`, `sdk/python/pyproject.toml`, `sdk/python/README.md`
- Test: `sdk/python/tests/test_approval.py` (new), `sdk/python/tests/fakes.py` (add the status route to the fake transport)

**Interfaces:**
- Produces:
  - `Veto._get(path) -> httpx.Response` (same error mapping and retry rule as `_post`) and a monotonic clock attribute `Veto._now: Callable[[], float] = time.monotonic` next to `_sleep`, so tests don't really sleep.
  - `Run.wait_for_approval(call_id: str, timeout: float = 30.0, poll_interval: float = 0.5) -> Literal["approved","denied","pending"]`. Returns `pending` on timeout. Polls `GET /v1/calls/{id}`; `VetoUnavailable`/`VetoRequestError` propagate (fail closed). `timeout <= 0` polls once. A status other than the known five raises `VetoUnavailable`.
  - `Run.guard(fn=None, /, *, tool=None, wait_for_approval: float | None = None, on_pending: Callable[[str, str], None] | None = None)`: on `require_approval`, call `on_pending(call_id, tool)` if given, then wait. `approved` → run the tool and report as usual. `denied` → raise `VetoBlocked` with a violation `human_review` whose message is `"A reviewer denied this call: <reason>"` (reason omitted if empty). `pending` → raise `ApprovalRequired(..., waited=<seconds>)`. With `wait_for_approval=None`, behavior is exactly as before.
  - `ApprovalRequired.__init__(..., waited: float | None = None)`; when set, `for_model()` says Veto is "still waiting for a person to approve {tool} after N seconds, so it has not run", and to tell the user. Default text unchanged.
- Version `0.2.0` → `0.3.0` in `pyproject.toml` and `__init__.py`. **Merging this publishes to PyPI after your approval in Actions** (`publish-sdk.yml`).

- [ ] **Step 1: Failing tests** with a fake transport and fake `_sleep`/`_now`: approved after 2 polls; denied with and without reason; timeout returns `pending` after the right number of sleeps; `timeout=0` polls once; 5xx while polling raises `VetoUnavailable` and the tool never runs (also with `fail_mode="open"`); guard approved path runs the tool once and reports `succeeded`; denied path doesn't run it and the exception's `for_model()` contains the reason; timeout path raises `ApprovalRequired` whose `for_model()` contains "waiting for a person"; `on_pending` called once with `(call_id, "issue_refund")`; default guard (no wait) behaves as in 0.2.0 (existing tests untouched).
- [ ] **Step 2:** `uv run pytest sdk/python/tests -q -p no:asyncio`. Expected: FAIL.
- [ ] **Step 3: Implement.** Poll loop: check status first, then sleep `min(poll_interval, remaining)`; deadline from `_now()`.
- [ ] **Step 4:** Same command, then `make sdk-test sdk-build`. Expected: PASS and a built wheel containing only `veto_guard` (the publish workflow checks that).
- [ ] **Step 5: Gates and commit** `feat: wait for approval in the SDK`. Update `tests/test_publish_workflow.py` only if it pins the version.

### Task 6: Webhook notification

**Files:**
- Create: `src/veto/api/notify.py`
- Modify: `src/veto/api/app.py` (`create_app(..., notifier=None)`), `src/veto/cli.py` (read `VETO_APPROVAL_WEBHOOK`, `VETO_PUBLIC_URL`)
- Test: `tests/api/test_notify.py` (new), `tests/test_cli.py`

**Interfaces:**
- Produces: `def approval_message(rec: CallRecord, public_url: str | None) -> dict[str, Any]` → `{"event":"approval_requested","call_id","run_id","tool","args","reasons":[messages],"approve_endpoint": "<public_url>/v1/calls/<id>/approve"}` (key omitted when no public URL). `class WebhookNotifier: __init__(url, *, client: httpx.AsyncClient | None, timeout=2.0)`, `async def __call__(rec) -> None` never raises; failures are logged without the URL's query string.
- `create_app` runs `notifier(record)` as a Starlette `BackgroundTask` on the `/v1/check` response only when `decision == "require_approval"` and the check was new (`replayed` is False).

- [ ] **Step 1: Failing tests:** payload shape and the omitted-key case; fired once per new pending call, not for `allow`/`block`, not on an idempotent replay; the response is returned before a slow notifier finishes (notifier awaiting an event the test sets after the response); a notifier that raises, a webhook returning 500 and a connect error all leave `/v1/check` at 200 and log a warning; the webhook URL must be `http(s)`: anything else makes `veto serve` exit 2 with a message (CLI test).
- [ ] **Step 2:** `uv run pytest tests/api/test_notify.py tests/test_cli.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** The notifier owns a lazily created `httpx.AsyncClient`, closed in the app lifespan.
- [ ] **Step 4:** Same command. Expected: PASS.
- [ ] **Step 5: Gates and commit** `feat: webhook for new pending approvals`.

### Task 7: CLI

**Files:**
- Create: `src/veto/approvals_cli.py`
- Modify: `src/veto/cli.py` (register `approvals` subparser; also read `VETO_ADMIN_TOKEN` in `_serve` and pass it to `create_app`; log a warning at startup when it is unset that approvals are disabled)
- Test: `tests/test_cli_approvals.py` (new)

**Interfaces:**
- Produces: `def run_approvals(args: argparse.Namespace, *, transport: httpx.BaseTransport | None = None) -> int`. Commands `veto approvals list`, `approve <call_id>`, `deny <call_id>`; flags `--url` (env `VETO_URL`, default `http://127.0.0.1:8080`), `--reviewer` (default the OS user), `--reason`. The token comes only from `VETO_ADMIN_TOKEN`, never a flag. Exit 0 ok, 1 server refused (401/409/404/unreachable, message on stderr), 2 usage or missing token.

- [ ] **Step 1: Failing tests** with `httpx.MockTransport`: list prints one line per call (id, tool, key args, age) oldest first and "no pending approvals" when empty; approve sends the right body and bearer header; 409 prints the server's message and exits 1; missing token exits 2 without making a request; the token never appears in output; unreachable server exits 1 with one line, no traceback.
- [ ] **Step 2:** `uv run pytest tests/test_cli_approvals.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** with httpx (already a dev dependency; add `httpx` to the runtime `dependencies` in `pyproject.toml` since the CLI and webhook now use it at runtime, and check `uv.lock` updates).
- [ ] **Step 4:** Same command, then `make validate replay`. Expected: PASS.
- [ ] **Step 5: Gates and commit** `feat: veto approvals CLI`.

### Task 8: Demo, docs, record

**Files:**
- Modify: `sim/demo_agent.py` (`make_tools(run, *, wait_for_approval=None, on_pending=None)`; replay path unchanged), `sim/chat.py`, `README.md`, `docs/DECISIONS.md`, `PROGRESS.md`
- Test: `tests/sim/test_chat.py`

- [ ] **Step 1: Failing tests** (`tests/sim/test_chat.py`, fake Veto transport as the existing tests do): with a pending-then-approved refund, `bot>` output follows, no "holding for approval" line is printed for a call that ended `approved`/`succeeded`; a denied call prints `veto> A reviewer denied issue_refund: <reason>`; while waiting, the chat prints `waiting for approval: veto approvals approve <call_id>` once. `CHAT_APPROVAL_WAIT` (seconds, default 120, 0 turns waiting off).
- [ ] **Step 2:** `uv run pytest tests/sim -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Chat passes `wait_for_approval` and an `on_pending` that prints the CLI command. `STOPPED` handling uses the call's final `status`.
- [ ] **Step 4:** `uv run pytest tests/sim -q`, then the manual demo below. Expected: PASS.
- [ ] **Step 5: Docs.** `DECISIONS.md`: D-027 (shared admin token, self-declared reviewer), D-028 (token-free agent status route), D-029 (approval is per call, never a rule, and an approved call keeps its original `decision`). README: a short "Approvals" section (token, the three admin calls, `wait_for_approval`). PROGRESS.md: new "Current state" (it is stale: it still names `feat/demo-ui`) and a log entry for this branch.
- [ ] **Step 6: Gates and commit** `docs: approvals decisions, README and progress`.

## Done-when check (run at the end, with the output pasted into the PROGRESS log)

With `VETO_ADMIN_TOKEN=... make run` and `LLM_BASE_URL=... make chat`: ask for a 250 refund of A-1001 after a lookup, the chat shows the wait line, run `veto approvals approve <id> --reason ok` in another terminal, and the refund completes. Repeat with `deny --reason "not damaged"`; the model tells the user why. Both also covered by the tests above without a model.

## Self-review

- Spec items 1-8 map to: 1 → T3, 2 → T1/T2, 3 → T4, 4 → T2/T4, 5 → T5, 6 → T6, 7 → T7, 8 → T8.
- Names used across tasks: `decide_approval`, `list_pending`, `get_call`, `wait_for_approval`, `on_pending`, `waited`, `human_review`, `approve_endpoint`, `VETO_ADMIN_TOKEN`, `VETO_APPROVAL_WEBHOOK`, `VETO_PUBLIC_URL`, `CHAT_APPROVAL_WAIT`.
- Not in this branch (later features): intent/scope on a decision (3), per-admin identity, UI, rule suggestions.
