# Bounded Auto-Activation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an admin say, per tool, how much Veto may change by itself: inside written limits a tested suggestion turns on without a person, outside them it waits, and after it turns on Veto watches the tool and rolls it back (and tells you) if the decision mix or the error rate moves too far.

**Architecture:** A per-tool mode and limits are stored on the server. A small promoter (`veto.auto`) runs inside `veto serve` on a timer and on demand (`POST /v1/auto/run`). Each pass does two things: it activates a proposed suggestion that is inside the limits and has enough evidence (using the same publish path and the same shadow gate as a human accept), and it judges every activation that is still being watched, rolling back or confirming it. It reuses feature 4 (versions, rollback), feature 6 (shadow run and report) and feature 7 (suggestions) and adds no new way to change rules. Every write that two servers could race on is a compare-and-set, so a second server doing the same pass changes nothing.

**Tech Stack:** Python 3.12, FastAPI, psycopg, pytest, ruff, mypy.

**Spec:** `docs/superpowers/plans/2026-12-10-learning-policies-roadmap.md` §8 "Bounded auto-activation" and `future_plans.md` §4 and "Monitor decision changes and errors after activation".

## Global Constraints

- Never commit to main; branch `feat/auto-promote`; no Claude co-author line; small commits.
- `make lint typecheck test sdk-test` before every commit; read each result. Postgres tests need `VETO_TEST_DATABASE_URL` (throwaway cluster, port 54329).
- A test that truncates a table must open (migrate) its store first, and every `TRUNCATE ... policy_versions` also lists `shadow_candidates, suggestions` and now `auto_settings, auto_activations`. New test files need unique basenames across `tests/`.
- This API never returns 422: bad bodies are `400 invalid_request`. Admin routes need `VETO_ADMIN_TOKEN` (503 if unset). Conflicts are 409.
- Memory and Postgres stores behave the same; contract tests run on both.
- The promoter never raises out of a pass, never changes a locked rule (it publishes with `actor="learner"`, D-040) and never blocks or slows a check.
- Nothing from a suggestion's text is pasted into CEL: this feature only reads limits and numbers.

## Decisions (proposed, waiting for your OK; recorded as D-051 to D-054)

- **D-051 Modes and limits.** A tool has a mode: `manual` (the default), `suggest` or `bounded`. `manual` means feedback is kept but no rule change is proposed: the server refuses `POST /v1/suggestions` for that tool with `409 mode_manual`, and `generate` skips the tool and says so. `suggest` is what feature 7 does today: suggestions are stored and a person accepts. `bounded` adds the promoter. **This changes feature 7:** today a tool with no setting accepts suggestions; after this feature it needs `veto auto set TOOL --mode suggest` first. I chose to follow the roadmap's "manual (the default)" literally. If you would rather keep feature 7 working with no setting, say so and I make the default `suggest` (cost: a new tool collects suggestions without anyone choosing it).
  Limits (stored with the mode, checked strictly, unknown keys refused): `equals` (arg → allowed values: the scope must pin that arg to one of them), `ceilings` (arg → number: the scope must have a maximum for that arg at or below it), `min_feedback` (default 5, at least 3), `min_checks` (default 50), `min_shadow_minutes` (default 60), `watch_minutes` (default 120), `min_watch_calls` (default 20), `max_error_rate` (default 0.2), `max_mix_shift` (default 0.3). A `bounded` setting needs at least one of `equals` or `ceilings`, so "bounded" can never mean "unbounded". There is no organization scope: Veto has no such concept yet.
- **D-052 What may activate by itself.** Only a `narrow` suggestion (it relaxes a hold, so it is the one that needs bounds). `hold` suggestions stay for a person. The promoter activates a suggestion only if all of these hold now: its tool is `bounded`; it is `proposed` and its base is the active version; its scope pins every `equals` arg to an allowed value and has a ceiling at or below every `ceilings` entry (a scope that says nothing about a limited arg is outside the limits); it rests on at least `min_feedback` decisions; its shadow run has at least `min_checks` checks, zero unexpected disagreements, was not truncated and began at least `min_shadow_minutes` ago (the same clean test as a human accept, plus time); no earlier automatic activation of that tool is still being watched. Anything else waits, with the reason printed by `veto auto run --dry-run`; it is not an error. Repeated approvals alone never activate anything: the shadow run on live traffic is the gate. The promoter loads the candidate into the shadow slot only when the slot is empty; if someone else holds it, it waits.
- **D-053 Activation record and authority.** An automatic activation publishes through `PolicyRuntime.publish(..., actor="learner")` with author `auto`, marks the suggestion accepted by `auto`, and stores an `auto_activations` row: tool, suggestion, new and previous version, the rule diff, the evidence (feedback count, shadow checks, disagreements, unexpected, first and last shadow time), the gate results as sent, the authority (`{"kind": "auto", "limits": <the limits as they were>}`), the time, the watch deadline and a status. The record is the audit trail; a limit edited later does not change it. The webhook of feature 1 gets `{"event": "auto_activated", ...}` (tool, versions, rule, no args).
- **D-054 Watch and roll back.** For `watch_minutes` after an automatic activation, each pass compares calls to that tool decided by the new version against calls decided by the previous version in the same-length window before. Trouble is: **error rate** (reported results with status `failed`, over reported results) above `max_error_rate`, once at least `min_watch_calls` results were reported; or **mix shift** (half the sum of absolute differences between the decision shares, 0 to 1) above `max_mix_shift`, once at least `min_watch_calls` calls were decided in each window. On trouble it reactivates the previous version with the active version as the expected one, records `rolled_back` with the numbers, sets the tool's mode to `suggest` (automation stops until a person looks), and sends `{"event": "auto_rolled_back", ...}` to the webhook. If the active version is no longer the one it activated (a person published or rolled back), it records `superseded` and does nothing else: it never overwrites a person's change. At the deadline with no trouble it records `confirmed`; with too few calls to judge it also records `confirmed` with `judged: false` in the numbers. A quiet tool is not proof of safety, and the record says so.
- **Not in this feature (deferred):** automatic `hold` suggestions, organization scopes, running `generate` inside the server, several auto changes per tool at once, per-limit history, sampling.

## File Structure

- `src/veto/state/migrations/008_auto.sql` (new); `src/veto/state/base.py`, `memory.py`, `postgres.py`, `tests/api/fake_store.py`: `AutoSetting`, `AutoActivation`, `CallStats` and their methods.
- `src/veto/auto/__init__.py`, `limits.py` (`AutoLimits`, limit and evidence checks), `watch.py` (`judge`), `promoter.py` (`AutoPromoter`) (all new).
- `src/veto/api/auto.py` (new): the `/v1/auto` routes. `app.py`, `models.py`, `suggestions.py` (mode gate), `notify.py` (`event`).
- `src/veto/auto_cli.py` (new); `src/veto/cli.py` (`veto auto`, `VETO_AUTO_POLL`); `src/veto/suggestions_cli.py` (skip manual tools).
- Docs: `docs/DECISIONS.md`, README "Automatic activation", PROGRESS.md.

## Review Focus

- A scope that does not mention a limited arg (no category pin, no ceiling) must fall outside the limits, not pass (Task 2).
- Two servers running a pass at once: exactly one activation row, one published version (Task 4).
- A person publishes or rolls back during the watch: `superseded`, nothing overwritten (Task 4).
- The previous version cannot be loaded, the store or the webhook is down: the pass logs and survives, the activation stays `watching` and is retried (Task 4).
- A tool with no traffic during the watch: `confirmed` with `judged: false`, never a rollback (Task 3).
- Limits edited between suggestion and activation: judged by the limits as they are now, and the record keeps the ones used (Task 4).

---

### Task 1: Store layer for settings, activations and call statistics

**Files:**
- Create: `src/veto/state/migrations/008_auto.sql`
- Modify: `src/veto/state/base.py`, `memory.py`, `postgres.py`, `tests/api/fake_store.py`, `tests/state/test_migrate.py`, `tests/state/test_store_contract.py`

**Interfaces:**
- Produces, in `veto.state.base`:
  - `AutoSetting(tool: str, mode: Literal["manual","suggest","bounded"], limits: dict[str, Any], updated_by: str, updated_at: datetime)`.
  - `AutoActivation(id: str, tool: str, suggestion_id: str, version: str, previous: str, diff: list[dict[str, Any]], evidence: dict[str, Any], gates: dict[str, Any], authority: dict[str, Any], activated_at: datetime, watch_until: datetime, status: Literal["watching","confirmed","rolled_back","superseded"], closed_at: datetime | None = None, close_reason: str | None = None, outcome: dict[str, Any] = {})`.
  - `CallStats(total: int, by_decision: dict[str, int], reported: int, failed: int)`.
  - Store methods: `set_auto_setting(s: AutoSetting) -> AutoSetting` (upsert by tool), `get_auto_setting(tool: str) -> AutoSetting | None`, `list_auto_settings() -> list[AutoSetting]` (by tool), `add_auto_activation(a: AutoActivation) -> AutoActivation` (the store sets `id`; `ConflictError` if the same `version` already has a row), `get_auto_activation(id) -> AutoActivation` (`NotFoundError`), `list_auto_activations(tool: str | None = None, status: str | None = None, limit: int = 100) -> list[AutoActivation]` (newest first), `close_auto_activation(id, status: Literal["confirmed","rolled_back","superseded"], reason: str, outcome: dict[str, Any], at: datetime) -> AutoActivation` (`ConflictError` unless the row is `watching`), `call_stats(tool: str, start: datetime, end: datetime, version: str | None = None) -> CallStats` (calls with `start <= created_at < end`, of that tool, optionally decided by that policy version; `reported` counts statuses `succeeded` and `failed`).

- [ ] **Step 1: Write the contract tests** in `tests/state/test_store_contract.py` (both stores via `make_store`): `test_auto_setting_upsert_and_list` (set twice for one tool keeps one row with the newer values; `get` of an unknown tool is `None`; list is ordered by tool), `test_auto_activation_roundtrip_and_unique_version` (add returns an id and every field; a second row for the same `version` raises `ConflictError`), `test_close_auto_activation_once` (first close returns `closed_at`, `close_reason`, `outcome`; a second close raises `ConflictError`; unknown id raises `NotFoundError`), `test_list_auto_activations_filters` (by tool, by status, newest first), `test_call_stats_counts_window_and_version` (checks of two tools and two policy versions, some reported `succeeded` or `failed`; the counts honor tool, window start inclusive and end exclusive, and version; a denied call counts in `by_decision` but never in `reported`).
- [ ] **Step 2: Run them to see them fail** (`uv run pytest tests/state/test_store_contract.py -k "auto or call_stats" -q`). Expected: errors for the missing methods on both stores.
- [ ] **Step 3: Migration 008** `auto_settings(tool PK, mode CHECK, limits jsonb, updated_by, updated_at)` and `auto_activations(id PK, tool, suggestion_id, version UNIQUE, previous, diff jsonb, evidence jsonb, gates jsonb, authority jsonb, activated_at, watch_until, status CHECK, closed_at, close_reason, outcome jsonb)` with an index on `(status, activated_at DESC)`, and `calls (tool, created_at)` if absent. Add the two dataclasses and the methods to `base.py`, `MemoryStore`, `PostgresStore` and `tests/api/fake_store.py` (use the existing suggestion code as the pattern; ids like `act-<n>` or a UUID as suggestions do; close is a single conditional `UPDATE ... WHERE status='watching'`). Update `tests/state/test_migrate.py` migration lists and every `TRUNCATE` that lists `suggestions`.
- [ ] **Step 4: Run the new tests, then the state tests** on both stores. Expected: pass.
- [ ] **Step 5: Commit** `feat: store auto settings, activations and call stats`.

### Task 2: Limits and evidence checks

**Files:**
- Create: `src/veto/auto/__init__.py`, `src/veto/auto/limits.py`, `tests/auto/test_auto_limits.py`

**Interfaces:**
- Consumes: `veto.learn.scope.Scope`, `veto.state.base.Suggestion`, `ShadowReport`.
- Produces:
  - `AutoLimits` (frozen dataclass) with the fields and defaults of D-051; `AutoLimits.parse(raw: dict[str, Any]) -> AutoLimits` raising `ValueError(message)` on an unknown key, a wrong type, a negative or non-finite number, `min_feedback < 3`, a rate outside 0 to 1, a non-name arg or an empty `equals` value list; `to_json() -> dict[str, Any]` (every field, including defaults, so a stored record shows what was used).
  - `scope_problems(limits: AutoLimits, s: Suggestion) -> list[str]`: empty when the suggestion is inside the limits (template `narrow`; each `equals` arg is pinned in the scope to an allowed value; each `ceilings` arg has a scope maximum at or below the ceiling).
  - `evidence_problems(limits: AutoLimits, s: Suggestion, rep: ShadowReport, now: datetime) -> list[str]`: empty when the evidence is enough (`min_feedback`, `min_checks`, zero unexpected, not truncated, `now - rep.first_at >= min_shadow_minutes`; no first shadow time is its own problem).

- [ ] **Step 1: Write the tests** (`tests/auto/test_auto_limits.py`): `test_parse_defaults_and_roundtrip`; `test_parse_refuses` (parametrized: unknown key, `min_feedback: 2`, `max_error_rate: 1.5`, `ceilings: {"amount": -1}`, `equals: {"category": []}`, `equals: {"cat egory": ["x"]}`, a bool for a number, `nan`); `test_scope_inside_limits_passes`; `test_scope_without_the_limited_arg_is_outside` (no category pin, a ceiling missing, a ceiling above the limit, a category not in the list, a `hold` suggestion: each gives a problem that names it); `test_evidence_each_requirement` (each of the five requirements fails alone, then all pass). Build suggestions with `Scope(...).to_json()`.
- [ ] **Step 2: Run them to see them fail** (import error).
- [ ] **Step 3: Implement** the three items in `limits.py`; the problems are short sentences an admin can read.
- [ ] **Step 4: Run the tests.** Expected: pass.
- [ ] **Step 5: Commit** `feat: auto limits and evidence checks`.

### Task 3: The watch judgment

**Files:**
- Create: `src/veto/auto/watch.py`, `tests/auto/test_auto_watch.py`

**Interfaces:**
- Consumes: `CallStats`, `AutoLimits`.
- Produces: `judge(before: CallStats, after: CallStats, limits: AutoLimits) -> Verdict` where `Verdict(trouble: str | None, judged: bool, numbers: dict[str, Any])` (frozen dataclass). `numbers` always holds `error_rate` (or None), `reported`, `mix_shift` (or None), `calls_before`, `calls_after`.

- [ ] **Step 1: Write the tests**: `test_error_rate_over_limit_is_trouble` (25 reported, 10 failed, limit 0.2, trouble text names 40% and 20%); `test_error_rate_at_limit_is_fine`; `test_too_few_results_to_judge_errors` (19 reported all failed, `min_watch_calls` 20: no trouble, `judged` False); `test_mix_shift_over_limit_is_trouble` (before 100 calls 80% allow, after 100 calls 20% allow: shift 0.6); `test_mix_shift_needs_both_windows` (after has 100 calls, before 5: no mix verdict); `test_no_traffic_is_not_trouble` (both empty: `trouble` None, `judged` False); `test_judged_when_either_check_could_run`.
- [ ] **Step 2: Run them to see them fail** (import error).
- [ ] **Step 3: Implement** `judge` as pure arithmetic (shift = half the sum of absolute share differences over the union of decisions).
- [ ] **Step 4: Run the tests.** Expected: pass.
- [ ] **Step 5: Commit** `feat: judge an automatic activation from call statistics`.

### Task 4: The promoter

**Files:**
- Create: `src/veto/auto/promoter.py`, `tests/auto/test_auto_promoter.py`
- Modify: `src/veto/api/notify.py` (`WebhookNotifier.event(message: dict[str, Any]) -> None`, never raises, same logging rule as `__call__`)

**Interfaces:**
- Consumes: `PolicyRuntime` (`sync`, `engine`, `candidate`, `set_candidate`, `publish`, `activate`), the Store, `expected_change`, `shadow_problems`, `is_stale` from `veto.api.suggestions`, Task 2 and 3.
- Produces: `AutoPromoter(runtime, store, *, clock=utc_now, notify: Callable[[dict[str, Any]], Awaitable[None]] | None = None)` with `async run(act: bool = True) -> list[Outcome]`, where `Outcome(kind: str, tool: str, detail: str, ref: str | None)` and `kind` is one of `activated`, `waiting`, `outside_limits`, `confirmed`, `rolled_back`, `superseded`, `watching`, `error`. A pass never raises: an exception from a store or the runtime becomes an `error` outcome and is logged without args. With `act=False` nothing is written (no candidate set, no publish, no close).

Pass order: (1) every `watching` activation: if the active version is not its version → `superseded`; else judge with `call_stats(tool, activated_at, now, version)` against `call_stats(tool, activated_at - watch, activated_at, previous)`; trouble → reactivate `previous` with `expected_active=version` (a `ConflictError` becomes `superseded`), close `rolled_back`, set the tool's setting to `suggest` by `auto`, notify; `now >= watch_until` with no trouble → `confirmed`; else `watching`. (2) for each `bounded` tool, the oldest `proposed` suggestion first: skip when stale; any limit or evidence problem → `outside_limits` (limits) or `waiting` (evidence), with the problems as detail; a `watching` activation of the tool → `waiting`; shadow slot empty → load this candidate and `waiting` ("shadow run started"), slot holds a different version → `waiting`; all clear → publish (`author="auto"`, parent the base, `actor="learner"`), decide the suggestion `accepted` by `auto`, add the activation (`watch_until = now + watch_minutes`), notify `auto_activated`, `activated`. At most one activation per tool per pass.

- [ ] **Step 1: Write the tests** on both stores (fixture over `make_store`; a real `PolicyRuntime` on the starter rules from the done-when tests; a fake clock list for `now`; shadow data created by sending real checks through `store.check` with the candidate evaluated, or `store.record_shadow` directly with the call ids): `test_inside_limits_activates_and_records` (suggestion with 5 feedback, 60 clean shadow checks first seen 2 hours ago: `activated`, the active version is the candidate, the suggestion is `accepted` by `auto`, the activation row has previous, diff, evidence, gates, authority with the limits used, `watching`), `test_outside_limits_waits_and_changes_nothing` (category not allowed, then ceiling too high, then missing pin: `outside_limits`, active version unchanged, no row), `test_not_enough_evidence_waits` (each of feedback, checks, minutes, one unexpected disagreement; the detail says which), `test_dry_run_writes_nothing` (all clear but `act=False`: reports `activated`-ready as `waiting`/`would activate`, active version unchanged and the slot untouched), `test_loads_candidate_only_into_an_empty_slot` (a different candidate held: `waiting`, slot unchanged; empty slot: set), `test_two_promoters_one_activation` (two `AutoPromoter` on one store and one runtime-per-server run `run()` concurrently with `asyncio.gather`: exactly one row, one published version), `test_hold_and_manual_and_suggest_tools_are_left_alone`, `test_one_watching_blocks_the_next_for_that_tool`, `test_spike_in_errors_rolls_back` (activation watching; send 25 calls decided by the new version and report 10 as `failed`: `rolled_back`, the active version is `previous`, setting is `suggest`, the notify callback saw `auto_rolled_back` with the numbers and no args), `test_mix_shift_rolls_back`, `test_person_publishes_during_watch_is_superseded` (the active version differs: `superseded`, the person's version stays), `test_watch_confirms_at_deadline` (calm calls, clock past `watch_until`: `confirmed`), `test_quiet_tool_confirms_unjudged` (`numbers["judged"]` is False), `test_failure_in_store_or_notify_does_not_raise` (a notify that raises: the activation still happens; a store method that raises in the judging step: an `error` outcome, the row stays `watching`, the next pass retries), `test_limits_edited_after_suggestion_use_current_limits` (the record carries the limits used).
- [ ] **Step 2: Run them to see them fail** (import error).
- [ ] **Step 3: Implement `AutoPromoter`** in `promoter.py` and `WebhookNotifier.event`. Use `store_errors`-free direct store calls inside a per-item `try`. The events: `{"event": "auto_activated" | "auto_rolled_back", "tool", "version", "previous", "rule_id", "suggestion", "reason"}` (`reason` only for a rollback, with the numbers); no call args.
- [ ] **Step 4: Run the tests on both stores.** Expected: pass.
- [ ] **Step 5: Commit** `feat: promoter activates inside limits and watches the result`.

### Task 5: API routes, the mode gate and the server loop

**Files:**
- Create: `src/veto/api/auto.py`, `tests/api/test_auto_api.py`
- Modify: `src/veto/api/app.py` (`auto_poll_seconds: float = 0.0` parameter, loop in the lifespan, `install_auto_routes`), `src/veto/api/models.py` (`AutoSettingRequest`, `AutoRunRequest`, `auto_setting_json`, `auto_activation_json`), `src/veto/api/suggestions.py` (the mode gate in `create`), `src/veto/cli.py` (`VETO_AUTO_POLL`, default 30 seconds, same duration format as `VETO_POLICY_POLL`)

**Interfaces:**
- Consumes: Task 1 to 4.
- Produces (all admin only): `GET /v1/auto` → `{"tools": [{tool, mode, limits, updated_by, updated_at}]}`; `PUT /v1/auto/{tool}` body `{"mode": "manual|suggest|bounded", "limits": {...}?, "actor": str}` → the setting (limits parsed with `AutoLimits.parse`, a failure is `400 invalid_request` with the message; `bounded` without `equals` or `ceilings` is `400`; limits are stored only for `bounded`); `GET /v1/auto/activations?tool=&status=&limit=` → `{"activations": [...]}`; `POST /v1/auto/run` body `{"dry_run": bool}` → `{"outcomes": [{kind, tool, detail, ref}]}`. `POST /v1/suggestions` for a tool whose mode is `manual` (or unset) → `409 mode_manual`.

- [ ] **Step 1: Write the API tests**: `test_modes_default_manual_and_set` (list empty; PUT bounded with limits; GET shows it with every default filled in), `test_bounded_needs_a_bound` and `test_bad_limits_are_400_not_422` (unknown key, wrong type), `test_suggestion_refused_for_manual_tool` (409 `mode_manual`; after PUT `suggest` it is created), `test_run_dry_and_real` (dry run lists `waiting`/`would activate` and changes nothing; a real run activates), `test_activations_list_and_filters`, `test_admin_token_required` (every route 401 without the token, 503 without a configured admin token), `test_loop_runs_a_pass` (`auto_poll_seconds=0.05`: an eligible suggestion activates without a request), `test_webhook_down_does_not_stop_activation` (a notifier whose `event` raises; the version is still active), `test_check_unaffected_by_promoter_error` (promoter store method raising: `/v1/check` still answers). Existing feature 7 tests that create suggestions first `PUT` the tool to `suggest`; use one shared helper in `tests/api/conftest.py`.
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement** the routes, the gate, the loop (a task like `follow_store`, cancelled in the lifespan `finally`, `auto_poll_seconds <= 0` means off, exceptions logged), and the notifier wiring (`getattr(notifier, "event", None)`). Update the feature 7 tests that now need a setting.
- [ ] **Step 4: Run the new tests, then the whole suite.** Expected: pass.
- [ ] **Step 5: Commit** `feat: auto routes, mode gate and background pass`.

### Task 6: The `veto auto` command and `generate` honoring modes

**Files:**
- Create: `src/veto/auto_cli.py`, `tests/test_cli_auto.py`
- Modify: `src/veto/cli.py`, `src/veto/suggestions_cli.py`, `tests/learn/test_cli_suggestions.py`

**Interfaces:**
- Produces: `veto auto list [--json]`; `veto auto show TOOL`; `veto auto set TOOL --mode manual|suggest|bounded [--equals ARG=V1,V2]... [--ceiling ARG=N]... [--min-feedback N] [--min-checks N] [--min-shadow-minutes N] [--watch-minutes N] [--min-watch-calls N] [--max-error-rate X] [--max-mix-shift X] [--actor NAME]`; `veto auto activations [--tool T] [--status S] [--json]`; `veto auto run [--dry-run]`. They use `VETO_URL` and `VETO_ADMIN_TOKEN` like the other admin commands. `veto suggestions generate` reads `GET /v1/auto` once, skips every tool that is `manual` and prints `skipped: <tool>: manual mode (veto auto set <tool> --mode suggest)`.

- [ ] **Step 1: Write the tests** (a real app on the memory store through the same helper as `test_cli_suggestions.py`): `test_auto_set_and_list_roundtrip` (the set line echoes mode and limits, `list` shows them), `test_auto_set_refuses_bad_input` (exit 2, nothing sent: a bad `--equals`, a non-number ceiling, `bounded` with no bound), `test_auto_run_dry_run_prints_outcomes`, `test_activations_table`, `test_generate_skips_manual_tools` (a manual tool prints `skipped` and stores nothing; the same tool set to `suggest` is proposed).
- [ ] **Step 2: Run them to see them fail.**
- [ ] **Step 3: Implement** `auto_cli.py` (argument parsing into the PUT body; plain output lines like the suggestions CLI) and the `generate` pre-check.
- [ ] **Step 4: Run the new tests and the CLI tests.** Expected: pass.
- [ ] **Step 5: Commit** `feat: veto auto command`.

### Task 7: Done-when test, decisions, docs and a real run

**Files:**
- Create: `tests/test_done_when_auto.py`
- Modify: `docs/DECISIONS.md` (D-051 to D-054), `README.md` ("Automatic activation"), `PROGRESS.md`

- [ ] **Step 1: Write the done-when test** on both stores, through the HTTP API with a real runtime and a fake clock. Three scenarios, from the roadmap's "Done when": (a) a suggestion inside the limits (category `damaged`, ceiling 250 against limits `equals category [damaged]`, `ceilings amount 300`) with enough evidence activates by itself: the next verified damaged 250 refund is `allow`, 251 and another category still `require_approval`, the activation row says `auto` with the limits, and the webhook saw `auto_activated`; (b) a second suggestion for the same tool outside the limits (ceiling 400, above 300) stays `proposed`, the active version does not move and `run --dry-run` names the ceiling; (c) after (a), 25 calls to the tool decided by the new version with 10 reported `failed` make the next pass roll back: the active version is the one before, the old behavior is back (250 damaged is `require_approval` again), the tool is in `suggest` mode, and the webhook saw `auto_rolled_back` with the error rate. Also: every counterexample of feature 7's test still decides as before after the rollback.
- [ ] **Step 2: Run it to see it fail, make it pass** (it should need no new production code beyond Tasks 1 to 6; any gap it finds is fixed test first and ledgered).
- [ ] **Step 3: Docs.** D-051 to D-054 as above (the final wording follows what was built), a README section with the modes, the limits, the watch, the webhook events and the one-time `veto auto set` step, PROGRESS.md entry.
- [ ] **Step 4: Full gates** (`make lint typecheck test sdk-test`, `make validate replay`), reading each result.
- [ ] **Step 5: Real run**: `veto serve` on Postgres with both tokens, a webhook receiver on localhost, `VETO_AUTO_POLL=1s`; approve three refunds with a category scope, `veto auto set refund --mode suggest`, `generate`, `veto auto set refund --mode bounded --equals category=damaged --ceiling amount=300 --min-checks 20 --min-shadow-minutes 0`, send traffic; watch it activate; then report failed results and watch it roll back; check the server log for no traceback and no token.
- [ ] **Step 6: Commit** `docs: bounded auto-activation decisions and README`, then `docs: auto-activation progress`.
