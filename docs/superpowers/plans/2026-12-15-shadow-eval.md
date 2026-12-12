# Shadow Testing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An admin can load a stored rule-set version as a candidate that is evaluated next to the active one on every check, after the active answer is final, and see where the two disagree. `veto test` can also replay stored admin decisions and boundary cases against a candidate.

**Architecture:** One candidate slot, shared through the store (append-only table, newest row wins, servers follow it by polling like the active version). `/v1/check` captures the run state it decided on; after the response is sent, a background task evaluates the candidate on that same state and writes the result onto the call (`calls.shadow`). The report is derived from those stored results, so it needs no second log and survives restarts. Replay-from-feedback and counterexamples are pure functions in `veto.replay` used by `veto test`.

**Tech Stack:** Python 3.12, FastAPI background tasks, psycopg, pytest, ruff, mypy.

**Spec:** `docs/superpowers/plans/2026-12-10-learning-policies-roadmap.md` §6 "Shadow testing" and `future_plans.md` §3 ("Boundary cases and counterexamples", "Shadow evaluation").

## Global Constraints

- Never commit to main; branch `feat/shadow-eval`; no Claude co-author line; small commits.
- `make lint typecheck test sdk-test` before every commit; read each result. Postgres tests need `VETO_TEST_DATABASE_URL` (throwaway cluster, port 54329).
- A test that truncates a table must open (migrate) its store first. New test files need unique basenames across `tests/`.
- This API never returns 422: bad bodies are `400 invalid_request`. Admin routes need `VETO_ADMIN_TOKEN` (503 if unset).
- Memory and Postgres stores behave the same; contract tests run on both.
- The candidate never changes an answer, a stored decision, a status or a response field: it only writes `calls.shadow`.

## Decisions (proposed, waiting for your OK; recorded as D-043 to D-046)

- **D-043 The slot.** One candidate at a time, any stored version except the active one (`400` if it is the active version, does not exist (`404`) or does not compile). Set and clear are rows in an append-only `shadow_candidates` table (`version` null means cleared), newest wins, like activations in D-037. Servers follow by the same poll as the active version (`VETO_POLICY_POLL`). Activating the candidate (a publish or rollback to it) clears the slot on the next poll, since comparing a version to itself says nothing.
- **D-044 When it runs.** The active decision is made and returned first. The candidate is evaluated in a background task after the response, on the very `RunState` and `now` the active decision used, then its result is written to `calls.shadow` as `{version, decision, violations}`. A candidate failure (compile, exception, store error) is logged and dropped; the check's answer, `latency_us` and stored decision do not depend on it. Retries answered from an idempotency key are not shadowed again. Cost: one more evaluation of CPU per check on the same event loop, and one more small write.
- **D-045 What counts as disagreement.** The two *decisions* differ (`allow`, `require_approval`, `block`). Rules that fired on one side only are counted per rule across disagreeing calls (`by_rule`), and each disagreement shows the change (`allow -> require_approval`). Calls where only the fired rules differ are not disagreements. The report covers calls whose `shadow.version` is the requested one: `checks`, `disagreements`, `by_rule`, `by_change`, `first_at`, `last_at` (the evidence feature 8 needs), and the newest 50 disagreements (call id, run, tool, both decisions, both rule lists). It reads at most the newest 5000 disagreements and says `truncated: true` past that.
- **D-046 Replay from feedback.** `veto test --feedback` fetches feedback from the server (admin token) and adds one labeled case per **learnable** decision: approved means the case must be `allow`, denied means `require_approval` (a held call stays held). `this_call` decisions are not lessons and are skipped. Cases carry the stored (redacted) args and context. `--counterexamples --baseline DIR` adds, for each approved learnable decision, variants labeled with what the **baseline** rules decide today, so any change shows up as a failing case: just over each `arg_max` limit, non-positive values (0, -1), far over the limit (x1000, the "hard cap" case), each `arg_equals` value replaced (other category), each context key removed (missing trusted fact), and the same call twice in one run (repeated call). Failed or wrong-order lookup is **not** generated: it needs to know which tool is the lookup, so it is left to hand-written traces.
- **Not in this feature (deferred):** suggestions (feature 7), auto-promotion (8), more than one candidate, sampling or rate limits for shadow evaluation, shadowing replays already stored, SDK support.

## File Structure

- `src/veto/state/migrations/006_shadow.sql`: `shadow_candidates`, `calls.shadow`.
- `src/veto/state/base.py`, `memory.py`, `postgres.py`, `tests/api/fake_store.py`: `ShadowCandidate`, `ShadowResult`, `ShadowReport`, and the store methods.
- `src/veto/shadow.py` (new): `shadow_result(...)`, `build_report(rows)`, pure and shared by both stores.
- `src/veto/api/runtime.py`: the candidate engine, `set_candidate`, `clear_candidate`, polling.
- `src/veto/api/app.py`, `models.py`: background evaluation, `GET /v1/shadow`, `POST /v1/shadow`.
- `src/veto/shadow_cli.py` (new), `src/veto/cli.py`: `veto shadow set|clear|report`; `veto test --feedback --counterexamples --baseline --url`.
- `src/veto/replay/feedback_cases.py` (new): `feedback_cases`, `counterexamples`.
- Docs: `docs/DECISIONS.md`, README "Shadow testing", `PROGRESS.md`.

## Review Focus

- A candidate that raises, loops on errors or does not compile: the active answer, status and latency are unchanged. (Task 2)
- A candidate set while checks are in flight: each check shadows against one candidate or none, never a mix. (Task 2)
- A candidate equal to the active version, missing, or non-compiling: refused, nothing stored. (Task 1)
- Activating or rolling back to the candidate clears the slot instead of comparing a version to itself. (Task 1)
- A retried (idempotent) check is not counted twice. (Task 2)
- Feedback with redacted args or a missing context: the case is still built and fails visibly rather than crashing `veto test`. (Task 4)
- A `this_call` approval is never turned into a lesson. (Task 4)

---

### Task 1: The candidate slot

**Files:**
- Create: `src/veto/state/migrations/006_shadow.sql`
- Modify: `src/veto/state/base.py`, `memory.py`, `postgres.py`, `tests/api/fake_store.py`, `src/veto/api/runtime.py`, `src/veto/api/app.py`, `src/veto/api/models.py`, `tests/state/test_migrate.py`
- Test: `tests/state/test_store_contract.py` (append), `tests/api/test_shadow_candidate.py` (new)

**Interfaces:**
- Produces: `ShadowCandidate(version: str | None, actor: str, at: datetime)`; `Store.set_shadow_candidate(version: str | None, actor: str) -> ShadowCandidate` (a non-null version must exist: `NotFoundError`); `Store.get_shadow_candidate() -> ShadowCandidate | None` (newest row; `None` if never set). Migration: `CREATE TABLE shadow_candidates (set_id bigserial PRIMARY KEY, version text REFERENCES policy_versions(version), actor text NOT NULL, at timestamptz NOT NULL)` and `ALTER TABLE calls ADD COLUMN shadow jsonb`.
- Runtime: `PolicyRuntime.candidate: Engine | None`; `async set_candidate(version: str | None, actor: str) -> ShadowCandidate` raising `PublishError` for the active version or one that does not compile; `refresh()` also reloads the candidate from the store, clears it when it equals the active version, and logs once for a stored candidate that does not compile.
- API: `POST /v1/shadow` body `{version: str | None, actor: str}` (admin) → `{"candidate": version|null}`; `GET /v1/shadow` (admin) → `{"candidate": version|null, "active": version}` (the report joins in Task 3).

- [ ] **Step 1: Failing tests.** Contract (both stores): `test_no_candidate_until_one_is_set` (`get_shadow_candidate()` is `None`), `test_set_then_clear_the_candidate` (set a published version, get it back with the actor; clear with `None`; get returns `version is None`), `test_a_candidate_must_be_a_stored_version` (`NotFoundError`). API (`tests/api/test_shadow_candidate.py`, MemoryStore, two published versions): set a candidate (200, `GET` shows it); setting the active version is `400 invalid_policies`; an unknown version is 404; a stored version that does not compile (insert directly through `store.publish_policy` with bad content) is 400 and the slot is unchanged; `null` clears; admin token required (401/503 like other admin routes); after a rollback to the candidate's version, `runtime.refresh()` clears the slot (`GET` shows `null`); a second runtime on the same store picks the candidate up through `refresh()`. Migration list tests (`test_migrate.py`) gain `006_shadow.sql`.
- [ ] **Step 2:** Run them. Expected: FAIL (no such methods, route or migration).
- [ ] **Step 3:** Implement as in Interfaces. `refresh()` returns what it returned before (active changed or not); the candidate reload is a separate private step called inside it so the app's poller needs no change.
- [ ] **Step 4:** New tests PASS; run the gates; also run `tests/state` against a freshly created empty database.
- [ ] **Step 5:** `git commit -m "feat: load a stored rule set as a shadow candidate"`.

### Task 2: Evaluate the candidate after the answer

**Files:**
- Create: `src/veto/shadow.py`
- Modify: `src/veto/state/base.py` (`ShadowResult`, `Store.record_shadow`), `memory.py`, `postgres.py`, `tests/api/fake_store.py`, `src/veto/api/app.py`, `src/veto/state/base.py` (`CallRecord.shadow`)
- Test: `tests/state/test_store_contract.py` (append), `tests/api/test_shadow_eval.py` (new)

**Interfaces:**
- Produces: `ShadowResult(version: str, decision: str, violations: list[Violation])`; `CallRecord.shadow: ShadowResult | None = None` (last field, default `None`); `Store.record_shadow(call_id: str, result: ShadowResult) -> None` (`NotFoundError` for an unknown call; writing twice keeps the first); `shadow.evaluate_candidate(candidate: Engine, call: Call, state: RunState, now: datetime) -> ShadowResult`.
- App: inside `check`, `decide(state)` also stores `state` in a local; when `runtime.candidate` was read once at the start of the check (same single read as `live`) is not `None` and the check was not a replay, a `BackgroundTask` runs `evaluate_candidate` then `store.record_shadow`, wrapped so any exception is logged at warning (type name only) and dropped. The notifier task and the shadow task both run (chain them in one task).

- [ ] **Step 1: Failing tests.** Contract: `test_a_shadow_result_is_stored_on_the_call` (check, `record_shadow`, `get_call(...).shadow` equals it, also through `get_run`), `test_recording_a_shadow_twice_keeps_the_first`, `test_recording_a_shadow_for_an_unknown_call_is_not_found`. API (`tests/api/test_shadow_eval.py`, real engine built from two small rule sets, e.g. refund held above 100 (active) and above 500 (candidate)): `test_the_candidate_is_evaluated_and_stored_after_the_check` (amount 200: response `require_approval`; stored `shadow.decision == "allow"` and `shadow.version == candidate`); `test_the_answer_is_identical_with_and_without_a_candidate` (same body twice on fresh apps: response JSON equal apart from `call_id`, stored `decision`, `violations`, `status`, `policy_version` equal); `test_the_candidate_sees_the_same_run_history_as_the_active_rules` (a rule on `history`: the shadow decision reflects the earlier call); `test_a_candidate_that_raises_does_not_change_the_answer` (monkeypatch `evaluate_candidate` to raise: 200, same decision, a warning logged, no `shadow` stored); `test_a_store_error_while_recording_is_dropped`; `test_an_idempotent_retry_is_not_shadowed_again` (`record_shadow` called once); `test_without_a_candidate_nothing_is_written` (`shadow is None`); `test_context_reaches_the_candidate` (a candidate rule on `context.claim.verified` with backend context); `test_the_candidate_cannot_see_or_alter_the_stored_decision_latency` (`latency_us` stored is measured before the candidate runs: assert the check's recorded latency does not include a monkeypatched 50 ms sleep in the candidate).
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. `evaluate_candidate` just calls `candidate.evaluate(call, state, now)` and wraps it; migration 006 already holds `calls.shadow` (Task 1); `_CALL_COLUMNS` gains `shadow` and `_record` parses it back into `ShadowResult`. `record_shadow` is `UPDATE calls SET shadow = %s WHERE call_id = %s AND shadow IS NULL`.
- [ ] **Step 4:** New tests PASS on both stores; full gates.
- [ ] **Step 5:** `git commit -m "feat: evaluate the shadow candidate after each check and keep its answer"`.

### Task 3: The disagreement report

**Files:**
- Modify: `src/veto/shadow.py` (`build_report`), `src/veto/state/base.py` (`ShadowReport`, `Store.shadow_report`), `memory.py`, `postgres.py`, `tests/api/fake_store.py`, `src/veto/api/app.py`, `src/veto/api/models.py`, `src/veto/cli.py`
- Create: `src/veto/shadow_cli.py`
- Test: `tests/test_shadow_report.py` (new, pure), `tests/state/test_store_contract.py` (append), `tests/api/test_shadow_api.py` (new), `tests/test_cli_shadow.py` (new)

**Interfaces:**
- Produces: `ShadowReport(version, checks, disagreements, by_rule: dict[str, int], by_change: dict[str, int], first_at, last_at, samples: list[ShadowSample], truncated: bool)`; `ShadowSample(call_id, run_id, tool, active_decision, candidate_decision, active_rules: list[str], candidate_rules: list[str], at)`; `Store.shadow_report(version: str, limit: int = 50) -> ShadowReport`; `shadow.build_report(version, calls: Sequence[CallRecord], limit, truncated) -> ShadowReport` (the one place the counting rules of D-045 live; both stores gather the rows and call it). `GET /v1/shadow` now also returns `{"report": ...}` for the candidate (`null` with no candidate), `GET /v1/shadow?version=V` reports on any version that has shadow results. CLI: `veto shadow set VERSION [--actor]`, `veto shadow clear [--actor]`, `veto shadow report [--version V] [--json]` (admin token from `VETO_ADMIN_TOKEN`, `--url`/`VETO_URL`, errors prefixed `veto shadow:`).

- [ ] **Step 1: Failing tests.** Pure: `build_report` counts checks and disagreements only for the requested version; counts `by_rule` over the symmetric difference of rule ids and `by_change` as `"allow -> require_approval"`; a call where only the rule ids differ is not a disagreement; samples are newest first and capped; `first_at`/`last_at` are the earliest and latest shadowed call times; empty input gives zeros and `None` times. Contract (both stores): a mix of shadowed and unshadowed calls, two candidate versions, report for each; the cap sets `truncated` (use a small internal cap through a keyword). API: `GET /v1/shadow` shows the report for the candidate; unauthenticated is 401; a version with no results gives zeros. CLI (`httpx.MockTransport` as `tests/test_cli_policies.py` does): `set` then `report` print the counts and the by-rule lines; `clear` works; missing token exits 2; an unknown version prints `veto shadow: 404 ...` and exits 1.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Postgres gathers rows with `WHERE shadow->>'version' = %s` for the totals (`count(*)`, `min/max(created_at)`) and the newest 5000 disagreeing rows (`shadow->>'decision' <> decision`) for the rest; add `CREATE INDEX calls_shadow_version ON calls ((shadow->>'version')) WHERE shadow IS NOT NULL` to migration 006 (edit it now: no release holds 006 yet).
- [ ] **Step 4:** PASS on both stores; full gates.
- [ ] **Step 5:** `git commit -m "feat: show where the shadow candidate disagrees, per rule and per change"`.

### Task 4: Replay from feedback, and counterexamples

**Files:**
- Create: `src/veto/replay/feedback_cases.py`
- Modify: `src/veto/cli.py` (`veto test --feedback --counterexamples --baseline --url`)
- Test: `tests/replay/test_feedback_cases.py` (new), `tests/test_cli_test_feedback.py` (new)

**Interfaces:**
- Produces: `feedback_cases(rows: Sequence[dict[str, Any]]) -> list[TraceLine]` where each row is a `GET /v1/feedback` item; `counterexamples(rows: Sequence[dict[str, Any]], baseline: Engine) -> list[TraceLine]` (labels are the baseline's decisions, from a replay of the generated lines through `replay_sync`). `veto test` gains `--feedback` (fetch rows from `--url`, default `VETO_URL` or the usual local URL, with `VETO_ADMIN_TOKEN`), `--counterexamples` (needs `--feedback` and `--baseline DIR`; exit 2 with a message otherwise); generated cases are added to those loaded from `--traces` and report under the file names `feedback` and `counterexamples`.
- Run ids: `fb-<feedback_id>` and `cx-<feedback_id>-<n>`; steps start at 1.

- [ ] **Step 1: Failing tests.** `feedback_cases`: an approved `category` row becomes one `allow` case with the row's tool, args and context; a denied `suggest` row becomes `require_approval`; a `this_call` row is skipped; an empty list gives `[]`; a row with missing optional fields (no `context`) still builds. `counterexamples` with a small baseline (refund held above 100, block above 10000): for an approved row with `arg_max {"amount": 300}` and args `{"amount": 250, "category": "damaged"}`, `arg_equals {"category": "damaged"}` and context `{"claim": {"verified": true}}` it makes the cases `over-limit` (amount 303.0), `non-positive` (0 and -1), `far-over` (300000), `other-category` (`damaged-other`), `missing-fact` (context without `claim`), `repeated` (two steps); each labeled with the baseline's decision (assert a few concrete labels, e.g. far-over is `block`); nothing is generated for denied rows or `this_call`. CLI (MockTransport for the feedback fetch): `veto test --feedback` on a candidate dir that allows 250 passes with exit 0 and shows the feedback cases in the summary; a candidate that holds 250 fails with the case named; `--counterexamples` without `--baseline` exits 2; a candidate that loosens the over-limit case fails it; redacted args (a feedback row missing a key the rule reads) gives a visible mismatch, not a crash.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Variants only touch the fields named in the row's `conditions` (and context keys); a numeric `arg_max` field is also taken from the args when present. Round "just over" to two decimals: `round(limit + max(abs(limit) * 0.01, 0.01), 2)`.
- [ ] **Step 4:** PASS; full gates.
- [ ] **Step 5:** `git commit -m "feat: replay admin decisions and boundary cases against a rule set"`.

### Task 5: End-to-end check, docs and progress

**Files:**
- Create: `tests/test_done_when_shadow.py`
- Modify: `docs/DECISIONS.md` (D-043 to D-046), `README.md` ("Shadow testing"), `PROGRESS.md`

- [ ] **Step 1:** The roadmap's done-when as one test over real HTTP, both stores: active rule holds refunds above 100; publish a second version that holds only above 500 (not activated); set it as the candidate; replay traffic through `/v1/check` (amounts 50, 100, 150, 400, 500, 600, plus one non-refund call); the report shows exactly the disagreements for 150 and 400 (`require_approval -> allow`, `by_rule` `{refund-large-needs-approval: 2}`, `checks` 7, `disagreements` 2), and **every response and stored decision equals a run with no candidate**. Expected: PASS.
- [ ] **Step 2:** Real run: two `veto serve` processes on one Postgres with `VETO_POLICY_POLL=1s`; set the candidate through one with `veto shadow set`, drive traffic with curl, read `veto shadow report` from the other; then `veto test --feedback --counterexamples --baseline policies/` against a candidate directory, with feedback created by approving a held call with `--scope category`. Record the output in PROGRESS.md.
- [ ] **Step 3:** Write D-043 to D-046 (from the Decisions section), the README section and the PROGRESS entry (checked, rulings, limits, your steps). Run `make lint typecheck test sdk-test validate replay`; read each result.
- [ ] **Step 4:** `git commit -m "docs: shadow testing decisions, README and progress"`.
