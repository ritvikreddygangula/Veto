# Trusted Context Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rules can read facts the agent cannot fake (`context.claim.verified`), supplied by the customer's backend through a separate, token-guarded input and stored with the call.

**Architecture:** `/v1/check` gains an optional `context` object. It is accepted only with `X-Veto-Context-Token` matching `VETO_CONTEXT_TOKEN`; otherwise the request is a 400 and nothing is stored. The engine exposes it to CEL as a top-level `context` variable, separate from `call.args`. The call row keeps it (new `calls.context`), the admin approval view and the feedback entry show it, the agent-facing run and call endpoints never do. Replay traces can carry `context`.

**Tech Stack:** Python 3.12, FastAPI, cel-python (`cel` env), psycopg, pytest, ruff, mypy.

**Spec:** `docs/superpowers/plans/2026-12-10-learning-policies-roadmap.md` §5 "Trusted facts" and `future_plans.md` "Use trusted facts".

## Global Constraints

- Never commit to main; branch `feat/trusted-context`; no Claude co-author line; small commits.
- `make lint typecheck test sdk-test` before every commit; read each result. Postgres tests need `VETO_TEST_DATABASE_URL` (throwaway cluster, port 54329).
- A test that truncates a table must open (migrate) its store first (the PR #17 CI failure).
- This API never returns 422: bad bodies are `400 invalid_request`.
- Admin and context credentials are compared in constant time and never logged or echoed.
- Memory and Postgres stores behave the same; contract tests run on both.
- Roadmap wording kept: "`context` is refused with 400 rather than ignored" without the token.

## Decisions (proposed, waiting for your OK; recorded as D-041 and D-042)

- **D-041 The channel.** `context` is an optional top-level JSON object on `POST /v1/check`. If the key is present at all (even `{}`), the request must carry header `X-Veto-Context-Token: <VETO_CONTEXT_TOKEN>`. Missing or wrong header, or a server with no token set, is `400 untrusted_context` and nothing is stored (no run, no call). The three messages differ only in the fix they name; a wrong token and a missing one say the same thing. A non-object `context` is `400 invalid_request`. A request with the header but no `context` is accepted as if both were absent (the header alone grants nothing).
- **D-042 Meaning in rules.** CEL gets `context` (a map, `{}` when absent), never merged into `call.args`. A rule that reads a fact that is not there errors like any missing key, so it follows the rule's `on_error` (default `violate`): an approval rule that tests `context.claim.verified` holds the call when the backend gave no claim. Context is stored with the call, shown to admins (`GET /v1/approvals`, `GET /v1/feedback`) and never on `GET /v1/runs/{id}` or `GET /v1/calls/{id}`, which agents can read. A retry with the same idempotency key returns the stored decision whatever context it carries (the key names one call). Feedback copies the context; `VETO_FEEDBACK_REDACT` paths that start with `context.` apply to it (prefix removed), all others to the args.
- **Not in this feature (ledgered as deferred):** the SDK sending context (an agent-side SDK holding the token defeats the point; a backend wrapper is a later, separate release), per-fact schemas or types, putting past calls' context into `history`, rotating or multiple tokens.

## File Structure

- `src/veto/engine/types.py`, `engine.py`, `cel.py`: `Call.context`; `context` CEL variable; context input checked like call args.
- `src/veto/replay/traces.py`, `runner.py`: optional `context` on a trace line.
- `src/veto/state/migrations/005_trusted_context.sql`: `calls.context`, `feedback.context`.
- `src/veto/state/base.py`, `memory.py`, `postgres.py`, `tests/api/fake_store.py`: `CheckInput.context`, `CallRecord.context`; `src/veto/feedback.py`: `FeedbackEntry.context`, `redact_context`.
- `src/veto/api/context.py` (new): the token guard. `app.py`, `models.py`: accept, guard, show to admins. `src/veto/cli.py`: `VETO_CONTEXT_TOKEN`.
- Docs: `docs/DECISIONS.md`, README "Trusted facts", `PROGRESS.md`.

## Review Focus

- An agent sending its own `context` without the token: 400, no run and no call stored. (Task 3)
- An agent putting `verified: true` in `args` while a rule needs `context.claim.verified`: still held. (Tasks 1, 4)
- NaN, infinity or a lone surrogate inside `context`: fails closed like the same value in args. (Task 1)
- Context not reachable by the agent through `GET /v1/runs/{id}` or `GET /v1/calls/{id}`. (Task 3)
- The token never appears in the access log or an error body. (Task 3)
- Retry of an idempotent check with different context: stored decision, not a re-evaluation. (Task 2)

---

### Task 1: The engine reads `context`; replay traces can supply it

**Files:**
- Modify: `src/veto/engine/types.py`, `src/veto/engine/cel.py`, `src/veto/engine/engine.py`, `src/veto/replay/traces.py`, `src/veto/replay/runner.py`
- Test: `tests/engine/test_context.py` (new), `tests/replay/test_context_traces.py` (new)

**Interfaces:**
- Produces: `Call(run_id, agent_id, tool, args, context: dict[str, Any] = field(default_factory=dict))`; CEL variable `context`; `TraceLine.context: dict[str, Any]`; trace key `"context"` (optional object).
- Consumes: nothing new.

- [ ] **Step 1: Failing tests** in `tests/engine/test_context.py`, using a one-rule engine built with `Engine.from_policy_set(PolicySet(...))` the way `tests/engine` already does (copy its helper). Rule `needs-verified`: tools `[refund]`, effect `require_approval`, violation `call.args.amount > 100 && !(has(context.claim) && context.claim.verified == true)`. Tests:
  - `test_a_verified_claim_in_context_allows`: amount 500, context `{"claim": {"verified": True}}` → `allow`.
  - `test_the_agent_saying_verified_in_its_args_does_not_allow`: amount 500, args `{"amount": 500, "claim": {"verified": True}}`, no context → `require_approval`.
  - `test_no_context_holds_the_call`: same rule, `Call` with no context → `require_approval`.
  - `test_a_rule_that_reads_a_missing_fact_follows_on_error`: rule `context.claim.verified != true` with `on_error: violate` → violation with `error=True`; with `on_error: ignore` (check the loader's spelling) → allow.
  - `test_context_integers_keep_their_type`: rule `context.limit == 5` allows an int `5` (not widened).
  - `test_nan_in_context_fails_closed`: context `{"claim": {"score": float("nan")}}` on the first rule → `require_approval` with `error=True`.
  - `test_lone_surrogate_in_context_fails_closed` likewise (`"\ud800"`).
  In `tests/replay/test_context_traces.py`: a trace file with `"context": {"claim": {"verified": true}}` and `expect: allow`, another line for the same rule without context and `expect: require_approval`, run through the existing replay entry point used by `tests/replay`; and `test_context_must_be_an_object` (a list gives `TraceError`).
- [ ] **Step 2:** `uv run pytest tests/engine/test_context.py tests/replay/test_context_traces.py -q`. Expected: FAIL (no `context` on `Call`, unknown variable, unknown trace key).
- [ ] **Step 3:** Add `context` to `Call` (default empty, `field(default_factory=dict)`). In `cel.new_env()` declare `"context": string_map`. In `engine._violations` add `"context": c.context` to the activation data. In `cel.make_activation` run `_check_call` on `data.get("context")` too and convert `context` without widening, like `call` (`k not in ("call", "context")`). Traces: `context` joins `_OPTIONAL`, read with `_object(obj, "context")`, stored on `TraceLine`; runner passes it into `Call` and `CheckInput` (the latter lands in Task 2: here pass it to `Call` only).
- [ ] **Step 4:** Re-run the two files. Expected: PASS. Then `make lint typecheck test sdk-test`; expected all green.
- [ ] **Step 5:** `git commit -m "feat: rules can read context, and replay traces can supply it"`.

### Task 2: Stores keep the context with the call and the feedback

**Files:**
- Create: `src/veto/state/migrations/005_trusted_context.sql`
- Modify: `src/veto/state/base.py`, `memory.py`, `postgres.py`, `src/veto/feedback.py`, `tests/api/fake_store.py`, `src/veto/replay/runner.py`
- Test: `tests/state/test_store_contract.py` (append, runs on both stores), `tests/test_feedback_module.py`

**Interfaces:**
- Produces: `CheckInput.context: dict[str, Any] = field(default_factory=dict)` (last field); `CallRecord.context: dict[str, Any] = field(default_factory=dict)` (last field); `FeedbackEntry.context: dict[str, Any] = field(default_factory=dict)` (last field); `redact_context(context, paths) -> dict`: a copy without keys at the dotted paths that start with `context.` (prefix stripped); `redact_args` now ignores paths that start with `context.`; `FeedbackRecord` round-trips `context` in both stores.
- Migration: `ALTER TABLE calls ADD COLUMN context jsonb NOT NULL DEFAULT '{}'; ALTER TABLE feedback ADD COLUMN context jsonb NOT NULL DEFAULT '{}';`

- [ ] **Step 1: Failing tests** (contract, both stores): `test_context_is_stored_with_the_call` (check with context `{"claim": {"verified": True}}`, then `get_call` returns it); `test_a_call_without_context_has_empty_context`; `test_an_idempotent_retry_with_different_context_returns_the_stored_call` (same key, same tool and args, different context → `replayed=True`, original context and decision); `test_feedback_keeps_the_context` (`decide_approval` with an entry whose context is set → `list_feedback` returns it). In `tests/test_feedback_module.py`: `test_redact_context_drops_only_context_paths` (`["context.claim.ssn", "card.number"]` → ssn removed from context, `card.number` untouched in context) and `test_redact_args_ignores_context_paths`.
- [ ] **Step 2:** Run them. Expected: FAIL (unknown field / missing function).
- [ ] **Step 3:** Add the fields and the migration; both stores write and read `context` (`Jsonb`, `_CALL_COLUMNS` and the feedback columns gain `context`; memory store deep-copies). `fake_store.py` carries it too. Runner passes `trace.context` into `CheckInput`. Idempotency comparison stays tool and args only.
- [ ] **Step 4:** Run the new tests on both stores (`VETO_TEST_DATABASE_URL` set), then the whole gates. Also verify migration on a **fresh empty database** by creating one and running `tests/state` against it. Expected: all pass.
- [ ] **Step 5:** `git commit -m "feat: store the trusted context with each call and its feedback"`.

### Task 3: `/v1/check` accepts context only with the token

**Files:**
- Create: `src/veto/api/context.py`
- Modify: `src/veto/api/app.py`, `src/veto/api/models.py`, `src/veto/cli.py`
- Test: `tests/api/test_context.py` (new), `tests/test_serve.py`, `tests/test_cli.py`

**Interfaces:**
- Produces: `make_context_guard(token: str | None) -> Callable[[Request], None]` raising `ApiError(400, "untrusted_context", ...)`; `create_app(..., context_token: str | None = None)`; `CheckRequest.context: dict[str, Any] | None = None`; header name constant `CONTEXT_HEADER = "x-veto-context-token"`; `approval_json` and `feedback_json` gain `"context"`; `call_json` does not. `veto serve` reads `VETO_CONTEXT_TOKEN` (empty means unset) and logs a warning-free note nowhere: no log line carries it. A `VETO_CONTEXT_TOKEN` equal to `VETO_ADMIN_TOKEN` makes `veto serve` exit 2 ("must differ").
- Consumes: `Call(..., context)`, `CheckInput(..., context)` from Tasks 1 and 2.

- [ ] **Step 1: Failing tests** in `tests/api/test_context.py` (app on `MemoryStore`, a rule needing `context.claim.verified`):
  - `test_context_without_the_token_is_400_and_stores_nothing`: 400, `error.code == "untrusted_context"`, then `GET /v1/runs/<run>` is 404 (no run).
  - `test_context_with_a_wrong_token_is_400_and_stores_nothing`.
  - `test_context_when_the_server_has_no_token_is_400`.
  - `test_empty_context_object_still_needs_the_token`.
  - `test_context_must_be_an_object` (list, string, null with token → 400 `invalid_request`).
  - `test_the_token_header_without_context_is_accepted_and_holds_the_call` (amount 500 → `require_approval`).
  - `test_a_verified_claim_from_the_backend_allows`; `test_the_agent_claiming_verified_in_args_is_held`.
  - `test_context_is_not_on_the_agent_endpoints`: after a checked call, `GET /v1/runs/{id}` and `GET /v1/calls/{id}` bodies contain no `"claim"` text.
  - `test_admins_see_the_context_on_approvals`: `GET /v1/approvals` shows it.
  - `test_the_token_is_not_in_the_access_log_or_errors`: capture logs for a bad-token request; neither the wrong nor the right token appears in log output or the response body.
  - `test_an_idempotent_retry_ignores_new_context`.
  - `test_approving_copies_context_into_feedback_and_redacts_context_paths` (app built with `feedback_redact=("context.claim.ssn",)`).
  In `tests/test_cli.py`: `test_serve_refuses_a_context_token_equal_to_the_admin_token` (exit 2).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement the guard (constant-time compare, same pattern as `make_admin_guard`; three situations → one message each: no token configured, header missing, header wrong, the last two worded identically). In `check`: if `body.context is not None`, run the guard before anything is stored; build `Call` and `CheckInput` with `body.context or {}`. `CheckRequest.context: dict[str, Any] | None`. Feedback entry: `args=redact_args(...)`, `context=redact_context(held.context, feedback_redact)`. `cli.py`: read `VETO_CONTEXT_TOKEN`, pass `context_token`, exit 2 when equal to the admin token.
- [ ] **Step 4:** Run the new tests then full gates. Expected: PASS and green.
- [ ] **Step 5:** `git commit -m "feat: accept trusted context on check, only with the context token"`.

### Task 4: End-to-end check, docs and progress

**Files:**
- Create: `tests/test_done_when_trusted_context.py`
- Modify: `docs/DECISIONS.md` (D-041, D-042), `README.md` ("Trusted facts" section: how a backend calls it, `curl` example, what the agent can and cannot do, redaction prefix), `PROGRESS.md`

- [ ] **Step 1:** The roadmap's done-when as one test over real HTTP (`httpx.ASGITransport`, both stores, Postgres when the URL is set; truncate only after the store is opened): a rule on `context.claim.verified`. (a) the agent puts `verified: true` in its own args → `require_approval`; (b) the agent sends `context` with no token → 400 and the run does not exist; (c) the backend sends the token and `claim.verified: true` → `allow`; (d) the backend sends `verified: false` → `require_approval`; (e) the stored call and the approval view carry the context; the run endpoint does not; (f) a replay trace file with the same rule and contexts passes through `veto test`. Expected: PASS.
- [ ] **Step 2:** Real run: `veto serve` with `VETO_CONTEXT_TOKEN` and `VETO_ADMIN_TOKEN` on the Postgres cluster, driven with curl for (a) to (e); note output in PROGRESS.md.
- [ ] **Step 3:** Write D-041 and D-042 (copy the Decisions section), the README section and the PROGRESS entry (what was checked, rulings, limits, your steps). Run `make lint typecheck test sdk-test validate replay`; read each result.
- [ ] **Step 4:** `git commit -m "docs: trusted context decisions, README and progress"`.
