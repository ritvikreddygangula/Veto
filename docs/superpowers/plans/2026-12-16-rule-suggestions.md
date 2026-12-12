# Rule Suggestions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn stored admin feedback into small, gated, reviewable rule changes: `veto suggestions generate` proposes a diff to one rule, every gate has run before anyone sees it, and `accept` publishes it through rule versions only after a clean shadow run.

**Architecture:** A pure `veto.learn` package groups feedback into scopes, fills one of two fixed templates (narrow an approval rule; add a durable hold) and gates the candidate with the code from features 2, 4 and 6. `generate` runs in the CLI (it needs your local trace files) and stores passing suggestions on the server. The server re-checks what it can (compiles, one rule changed, locked rules untouched, still based on the active version) and holds the review state. Accept needs a clean shadow run of that exact version, then publishes with the learner rules of D-040. No model is involved in a check, and none is needed at all unless `--llm` is passed.

**Tech Stack:** Python 3.12, FastAPI, psycopg, pytest, ruff, mypy; the optional model uses the existing `LlmClient`.

**Spec:** `docs/superpowers/plans/2026-12-10-learning-policies-roadmap.md` §7 "Rule suggestions" and `future_plans.md` §§1-3.

## Global Constraints

- Never commit to main; branch `feat/rule-suggestions`; no Claude co-author line; small commits.
- `make lint typecheck test sdk-test` before every commit; read each result. Postgres tests need `VETO_TEST_DATABASE_URL` (throwaway cluster, port 54329).
- A test that truncates a table must open (migrate) its store first, and every `TRUNCATE ... policy_versions` also lists `shadow_candidates` and now `suggestions`. New test files need unique basenames across `tests/`.
- This API never returns 422: bad bodies are `400 invalid_request`. Admin routes need `VETO_ADMIN_TOKEN` (503 if unset).
- Memory and Postgres stores behave the same; contract tests run on both.
- A suggestion is a diff to **one** rule (changed or added), never the whole set. Locked rules are never touched. No suggestion has an empty scope.
- Nothing from feedback text is pasted into CEL: only values that pass the checks in `veto.learn.scope`.

## Decisions (proposed, waiting for your OK; recorded as D-047 to D-050)

- **D-047 What a suggestion is.** Two templates. **Narrow**: an approval (`require_approval`) rule that held the calls becomes `(old) && !(scope)`, where the scope is the admin-stated `arg_max` ceiling (the lowest one among the agreeing decisions), the `arg_equals` values, and the trusted facts every agreeing decision carried. **Hold**: a new `require_approval` rule whose violation is the scope of calls admins keep denying, a durable guard that stays in force when other rules are narrowed. The scope names the tool (`call.tool == ...` when the rule covers more than that tool). Admin-stated conditions with an `agent_id` are not supported yet: such groups are skipped with a reason.
- **D-048 When Veto proposes.** Only from `category` and `suggest` decisions that are learnable (`this_call` never). Decisions group by tool plus scope fingerprint (the `arg_equals` items and the names of the `arg_max` fields). A group proposes only after `--min-agree N` (default 3) decisions that agree; a group with both approvals and denials, a scope that overlaps a group of the opposite outcome (one decision's own args satisfy the other's scope), decisions that carry different trusted-fact key sets, more than one rule that held the calls, or an empty scope makes **no suggestion**, and `generate` prints why. A narrow suggestion is for the one approval rule common to its decisions; it never touches block rules.
- **D-049 The gates, and where they run.** Before a suggestion is stored, `generate` checks: (1) it compiles and changes exactly one rule, not a locked one; (2) your labeled traces: the candidate may not get a label wrong that the active rules got right, and may change a decision only on traces inside the scope (a label that would have to change is a failure, never relabeled); (3) the feedback cases (feature 6): the group's own cases now pass and no case gets worse; (4) the counterexamples labeled by the active rules: zero changes. Only suggestions that pass are stored. The server re-checks what it can without your files (compiles, one rule differs, locked rules, the base is the active version) and keeps the gate results as sent (admin-token client). Gate 5 is the shadow run, below.
- **D-050 Review and accept.** `list`, `show` (the diff, the reason, the feedback behind it, the expected decision changes, the gate results, the shadow state), `reject`, `shadow` and `accept`. `shadow ID` stores the candidate version without activating it and loads it as the shadow candidate (feature 6). `accept ID` is refused (`409`) unless: the suggestion is still proposed; its base version is still the active one (`stale_suggestion` otherwise: regenerate); its version has at least `VETO_SUGGEST_MIN_SHADOW` shadowed checks (default 20) and every shadow disagreement is inside the scope and goes the intended way (`allow` for narrow, `require_approval` for hold), with the scan not truncated. Then it publishes through `PolicyRuntime.publish(..., actor="learner")`, so locked rules are refused again, and records who accepted. There is no force flag: to skip the shadow run, publish by hand with `veto policies publish`.
- **Optional model (off by default).** With `--llm`, a `suggest` decision that has no conditions gets them read from its free-text reason, as structured output with the fields `arg_max` and `arg_equals` only. Every value is checked against the call's own stored args: a field must exist in the args, an `arg_equals` value must equal it, an `arg_max` ceiling must be at least the call's own value. Anything else is refused and the decision stays unscoped. It never writes CEL and never runs in a check.
- **Not in this feature (deferred):** auto-activation and the watch-and-roll-back loop (feature 8), per-reviewer identity, agent-specific scopes, other templates, suggestions that touch more than one rule, background generation inside the server (`generate` is a command you run).

## File Structure

- `src/veto/learn/scope.py` (new): `Scope`, `scope_clause`, `scope_matches`, value checks.
- `src/veto/learn/propose.py` (new): grouping, conflicts, templates, `propose`.
- `src/veto/learn/gates.py` (new): `gate_suggestion`.
- `src/veto/learn/reasons.py` (new): optional model reading of reasons.
- `src/veto/state/migrations/007_suggestions.sql`; `base.py`, `memory.py`, `postgres.py`, `tests/api/fake_store.py`: `Suggestion`, suggestion methods, `put_policy_version`, `ShadowReport.unexpected`.
- `src/veto/api/app.py`, `models.py`: the `/v1/suggestions` routes; `src/veto/cli.py` (`VETO_SUGGEST_MIN_SHADOW`, wiring).
- `src/veto/suggestions_cli.py` (new).
- Docs: `docs/DECISIONS.md`, README "Rule suggestions", `PROGRESS.md`.

## Review Focus

- Conflicting decisions, in one group or across overlapping scopes, make no suggestion. (Task 1)
- A suggestion never has an empty scope, and a trusted fact is in the scope only if every agreeing decision carried it. (Task 1)
- A candidate that compiles but is wrong fails its own feedback cases, the traces or the counterexamples and is never stored. (Task 2)
- A locked rule is never edited, at generate time or at accept time. (Tasks 1, 3)
- Accept after the active version moved, twice, or without a clean shadow run is refused and changes nothing. (Tasks 3, 4)
- A model that returns a field the call does not have, a looser ceiling than the call's own value, or CEL: refused. (Task 6)
- A rule edit built from a string with quotes, backslashes or newlines cannot inject CEL. (Task 1)

---

### Task 1: Scopes, grouping and the two templates

**Files:**
- Create: `src/veto/learn/__init__.py`, `src/veto/learn/scope.py`, `src/veto/learn/propose.py`
- Test: `tests/learn/test_scope.py`, `tests/learn/test_propose.py` (new; unique basenames)

**Interfaces:**
- Produces: `Scope(tool: str, equals: dict[str, str|int|float|bool], maximum: dict[str, float], facts: dict[str, str|int|float|bool])` with `to_json()` and `Scope.from_json(raw)`; `scope_clause(scope: Scope, *, include_tool: bool) -> str` (CEL, built only from checked names and literals); `scope_matches(scope: Scope, tool: str, args: dict, context: dict) -> bool` (pure Python mirror of the clause); `Proposal(template: Literal["narrow","hold"], tool: str, rule_id: str, scope: Scope, before: str | None, after: str, candidate: PolicySet, feedback_ids: list[str], reason: str, intended: Literal["allow","require_approval"])`; `Skipped(tool: str, why: str, feedback_ids: list[str])`; `propose(rows: Sequence[dict], active: PolicySet, *, min_agree: int = 3) -> list[Proposal | Skipped]` where `rows` are `GET /v1/feedback` items.
- Behavior pinned by D-047/D-048. Rule ids: narrow keeps the rule's id; hold is `hold-<tool>-<8 hex of sha256 of the scope json>`.

- [ ] **Step 1: Failing tests.** `test_scope.py`: `scope_clause` for a full scope gives exactly `has(call.args.amount) && call.args.amount <= 300.0 && has(call.args.category) && call.args.category == "damaged" && has(context.claim) && has(context.claim.verified) && context.claim.verified == true`; `include_tool=True` prefixes `call.tool == "issue_refund" && `; a string value with a quote, a backslash or a newline is refused (`ValueError`); a field name that is not a plain identifier is refused; an empty scope is refused by `scope_clause`; `scope_matches` agrees with the clause on a table of calls (at the ceiling, over it, missing field, wrong category, missing fact, fact false, wrong tool, bool vs number not confused: `1` is not `true`); `Scope.from_json(to_json())` round-trips. `test_propose.py` (feedback rows built like `tests/replay/test_feedback_cases.py`, active rules from a small YAML where `refund-held` holds above 100 and `refund-cap` blocks above 10000): three agreeing approvals (`arg_max {"amount": 300}`, `arg_equals {"category": "damaged"}`, contexts all `{"claim": {"verified": true}}`, violations naming `refund-held`) give one **narrow** `Proposal` whose `after` is `(call.args.amount > 100) && !(<clause>)` and whose candidate set differs from the active one only in that rule; two decisions give a `Skipped` saying "needs 3"; the ceiling is the lowest stated (300, 250 gives 250); a fact is in the scope only if every decision has it with the same value; decisions with different fact key sets give `Skipped` ("different trusted facts"); an approval group and a denial group with overlapping scope give no suggestion for either; the same group with one denial among the approvals gives `Skipped` ("conflicting"); a decision with `agent_id` conditions gives `Skipped`; decisions with empty conditions give `Skipped` ("no scope"); calls held by two rules give `Skipped` ("more than one rule"); a rule marked `locked: true` gives `Skipped` ("locked"); a `this_call` row is ignored; denials (3 agreeing) give one **hold** `Proposal` with a new `require_approval` rule and the intended change `require_approval`; a rule covering `*` or several tools gets `call.tool == ...` in the exemption; the proposal is stable (same rows in another order give the same candidate version id).
- [ ] **Step 2:** Run them. Expected: FAIL (no package).
- [ ] **Step 3:** Implement. Group key: tool + sorted `arg_equals` items + sorted `arg_max` field names (+ outcome checked separately for conflicts). Numbers in clauses use the existing `_decimal` style (a double literal); integers and bools in `equals` use int and `true`/`false` literals; strings must match `[ !#-\[\]-~]{1,64}`. Narrow edits only a rule with effect `require_approval` named in every decision's `violations`; hold adds a rule with `source="learned"`, a `description` that says how many decisions it came from, and a `message` that says the same.
- [ ] **Step 4:** Tests PASS; `make lint typecheck test sdk-test`.
- [ ] **Step 5:** `git commit -m "feat: turn agreeing admin decisions into a narrowed or added rule"`.

### Task 2: The gates

**Files:**
- Create: `src/veto/learn/gates.py`
- Test: `tests/learn/test_gates.py` (new)

**Interfaces:**
- Consumes: `Proposal`, `scope_matches` (Task 1); `gate`, `GateReport`, `DecisionChange` (`veto.assist.gate`); `feedback_cases`, `counterexamples` (`veto.replay.feedback_cases`); `locked_changes`, `diff_policies` (`veto.policy`).
- Produces: `GateResult(passed: bool, checks: list[GateCheck], expected_changes: dict[str, int])` and `GateCheck(name: str, passed: bool, detail: str)`; `gate_suggestion(proposal: Proposal, active: PolicySet, traces: list[TraceLine], rows: Sequence[dict]) -> GateResult`. Check names: `compiles`, `one-rule`, `locked`, `traces`, `feedback`, `counterexamples`. `expected_changes` counts decisions that change on traces and feedback cases, keyed `"allow -> require_approval"` style, and `{}` when none.

- [ ] **Step 1: Failing tests.** With the Task 1 fixtures: the good narrow proposal passes all six checks and `expected_changes` is `{"require_approval -> allow": <the group's cases + in-scope traces>}`; a proposal whose clause is widened by hand (scope without the category) fails `counterexamples` ("other-category") and `traces` (an out-of-scope trace changes); a candidate that does not compile fails `compiles` and stops further checks (their `passed` is `False`, detail "not run"); a candidate that changes two rules fails `one-rule`; a rule with `locked: true` fails `locked`; a labeled trace in scope that expects `require_approval` makes `traces` fail with the trace named (the label is never changed to fit); a trace the active rules already got wrong that stays wrong does not fail; the group's own feedback case still held fails `feedback`; no traces given fails with "no traces to check the rules against" rather than passing; the hold template with no decision changes passes with `expected_changes == {}`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement with the existing `gate()` and replay helpers; "intended" means `scope_matches(proposal.scope, trace.tool, trace.args, trace.context)` and the decision after equals `proposal.intended`.
- [ ] **Step 4:** PASS; gates.
- [ ] **Step 5:** `git commit -m "feat: gate a suggested rule on traces, feedback and counterexamples"`.

### Task 3: Store and API for suggestions

**Files:**
- Create: `src/veto/state/migrations/007_suggestions.sql`
- Modify: `src/veto/state/base.py`, `memory.py`, `postgres.py`, `src/veto/state/__init__.py`, `tests/api/fake_store.py`, `src/veto/api/app.py`, `src/veto/api/models.py`, `tests/state/test_migrate.py`, every `TRUNCATE`/`DROP TABLE` list in tests that names `shadow_candidates`
- Test: `tests/state/test_store_contract.py` (append), `tests/api/test_suggestions_api.py` (new)

**Interfaces:**
- Produces: `Suggestion(id, status: Literal["proposed","accepted","rejected"], template, tool, rule_id, base_version, candidate_version, content, scope: dict, reason, feedback_ids: list[str], gates: dict, author, created_at, decided_by: str|None, decided_at: datetime|None, decision_reason: str|None, accepted_version: str|None)`; `Store.add_suggestion(s) -> Suggestion` (the store sets `id` and `created_at`; `ConflictError` if a suggestion with that `candidate_version` exists, in any status); `get_suggestion(id)` (`NotFoundError`); `list_suggestions(status=None, limit=100)` newest first; `decide_suggestion(id, status, reviewer, reason, accepted_version=None) -> Suggestion` (`ConflictError` unless proposed); `put_policy_version(pv) -> PolicyVersion` (stores a version without activating it; an existing id keeps its row; not part of activations).
- API (admin): `POST /v1/suggestions` body `{template, tool, rule_id, base_version, content, scope, reason, feedback_ids, gates, author}` → 201 with the suggestion. The server compiles `content`, requires exactly one rule to differ from the base version's rules (`diff_policies`), refuses locked changes (`locked_changes`), requires `base_version` to be the active version (409 `stale_suggestion`), sets `candidate_version` to the compiled set's version, and refuses when `gates.passed` is not `true` (400). `GET /v1/suggestions?status=` and `GET /v1/suggestions/{id}` (each with `stale: bool`, true when its base is no longer active); `POST /v1/suggestions/{id}/reject` body `{reviewer, reason}`.
- Migration: `suggestions` table with those columns, `UNIQUE (candidate_version)`, an index on `(status, created_at DESC)`; `TRUNCATE` lists gain `suggestions`.

- [ ] **Step 1: Failing tests.** Contract (both stores): add and get round-trip every field including `gates` and `scope` JSON; list newest first and filtered by status; a second suggestion with the same `candidate_version` is `ConflictError`; `decide_suggestion` to accepted and then rejected is `ConflictError`; unknown id `NotFoundError`; `put_policy_version` makes the version readable with `get_policy_version`, does not change `get_active_policy`, and leaves `list_activations` unchanged; putting an existing id keeps the original row. API (`MemoryStore`, real engine): create a valid suggestion (201, status `proposed`, `stale` false); failed gates are 400; content that does not compile is 400 `invalid_policies`; content that changes two rules is 400; a locked rule changed is 400; a base that is not active is 409 `stale_suggestion`; the same content twice is 409 `already_suggested`; list and show; reject then reject again is 409; after a publish moves the active version, `GET` shows `stale: true`; admin token needed on every route.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS on both stores; also run `tests/state` on a freshly created empty database; gates.
- [ ] **Step 5:** `git commit -m "feat: store and review suggested rule changes"`.

### Task 4: The shadow gate and accept

**Files:**
- Modify: `src/veto/state/base.py`, `src/veto/state/shadow_report.py`, `memory.py`, `postgres.py`, `tests/api/fake_store.py`, `src/veto/api/app.py`, `src/veto/api/models.py`, `src/veto/cli.py`
- Test: `tests/test_shadow_report.py` (append), `tests/state/test_store_contract.py` (append), `tests/api/test_suggestions_accept.py` (new)

**Interfaces:**
- Produces: `Store.shadow_report(version, limit=50, expected: Callable[[CallRecord], bool] | None = None)` and `ShadowReport.unexpected: int | None` (disagreements for which `expected` is false; `None` without a predicate); `create_app(..., suggest_min_shadow: int = 20)` and env `VETO_SUGGEST_MIN_SHADOW` (a whole number of 0 or more; bad value exits 2); `POST /v1/suggestions/{id}/shadow` (admin): `put_policy_version` the candidate (parent = base, author `suggestion`) and `runtime.set_candidate`, returns `{"candidate": version}`; `POST /v1/suggestions/{id}/accept` body `{reviewer, reason}` returns the suggestion with `accepted_version`.
- Accept order of refusals (all 409 unless noted, each leaves everything unchanged): not proposed; `stale_suggestion`; `shadow_not_clean` with the report's counts in the message (fewer than the minimum checks, any unexpected disagreement, or a truncated scan). Then `runtime.publish(content, reviewer, base_version, actor="learner")` (a `PublishError` is 400), then `decide_suggestion(..., "accepted", accepted_version=version)`.
- Expected predicate: `scope_matches(scope, rec.tool, rec.args, rec.context)` and `rec.shadow.decision == intended` (`allow` for narrow, `require_approval` for hold; the suggestion's `template` decides).

- [ ] **Step 1: Failing tests.** Pure/contract: `build_report(..., expected=...)` counts `unexpected` only among real disagreements; both stores give the same `unexpected` for a seeded mix (one in scope going the intended way, one in scope going the other way, one out of scope). API: `shadow` loads the candidate (`GET /v1/shadow` shows it) and does not change the active version or add an activation; accept with no shadow traffic is `409 shadow_not_clean`; with `suggest_min_shadow=0` and no traffic accept succeeds and the new version is active, the rule text is the suggestion's, and `accepted_version` is recorded; with `suggest_min_shadow=3`, three in-scope checks that the candidate allows make accept succeed; one out-of-scope check where the candidate differs makes it `shadow_not_clean`; an in-scope check going the wrong way makes it `shadow_not_clean`; accept twice (second is 409, one new activation only); accept after another publish is `stale_suggestion` and publishes nothing; a suggestion that edits a rule marked locked in the stored base (stored by hand) is 400 at accept; two concurrent accepts end with one activation.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Accept re-reads the active version; the publish and the status change are not one transaction, so the status change is made `ConflictError`-safe and a lost race returns 409 after the (idempotent) publish.
- [ ] **Step 4:** PASS on both stores; gates.
- [ ] **Step 5:** `git commit -m "feat: accept a suggestion only after a clean shadow run"`.

### Task 5: `veto suggestions`

**Files:**
- Create: `src/veto/suggestions_cli.py`
- Modify: `src/veto/cli.py`
- Test: `tests/test_cli_suggestions.py` (new)

**Interfaces:**
- Produces: `veto suggestions [--url URL] generate --traces PATH [--min-agree N] [--tool T]`, `list [--status S] [--json]`, `show ID [--json]`, `shadow ID`, `accept ID [--reviewer] [--reason]`, `reject ID [--reviewer] [--reason]`; admin token from `VETO_ADMIN_TOKEN`; errors prefixed `veto suggestions:`; reviewer defaults to the OS user. `generate` fetches the feedback (500 newest), the active version and its content, runs `propose` and `gate_suggestion`, posts each passing proposal, and prints one line per outcome: `proposed ID ...`, `skipped TOOL: reason`, `failed TOOL: <failed check names>`, `already suggested ...`. Exit 0 whenever it ran; 2 for usage; 1 for server errors.
- `show` prints: the title line (id, template, tool, rule, status, `STALE` when stale), the diff (`- before` / `+ after`, or the new rule), the scope in words, the reason, the feedback behind it (ids, reviewers, reasons), the expected decision changes, the gate table, and the shadow state (checks, disagreements, unexpected, from `GET /v1/shadow?version=`).

- [ ] **Step 1: Failing tests** with `httpx.MockTransport` as in `tests/test_cli_shadow.py`: `generate` against canned feedback and a canned active version posts exactly one suggestion with the gates attached; prints `skipped` lines with the reasons from `propose`; a candidate that fails a gate prints `failed` and posts nothing; a 409 `already_suggested` prints `already suggested` and exits 0; missing token exits 2; `list` marks stale and shows status; `show` prints the diff lines, the reviewer reasons, the gate names and the shadow counts; `shadow`, `accept` and `reject` send the right bodies; an accept refused with `shadow_not_clean` prints the server's message and exits 1; unknown id is `veto suggestions: 404 ...` and exit 1.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement; reuse `approvals_cli._json`, `_transport` and the `--url` handling of the other admin CLIs.
- [ ] **Step 4:** PASS; gates.
- [ ] **Step 5:** `git commit -m "feat: veto suggestions generate, list, show, shadow, accept and reject"`.

### Task 6: Optional model reading of reasons

**Files:**
- Create: `src/veto/learn/reasons.py`
- Modify: `src/veto/suggestions_cli.py`
- Test: `tests/learn/test_reasons.py` (new), `tests/test_cli_suggestions.py` (append)

**Interfaces:**
- Produces: `read_reason(client: LlmClient, row: dict) -> Conditions | None` (None when the reply is unusable or fails validation; never raises for a bad answer) used by `generate --llm` for `suggest` decisions whose `conditions` are empty. The model is sent only the reason text and the names and kinds (not values) of the call's args. Reply format: one JSON object `{"arg_max": {FIELD: NUMBER}, "arg_equals": {FIELD: VALUE}}`. Validation: only those two keys; each field exists in the row's args; an `arg_equals` value equals the arg's value; an `arg_max` ceiling is a finite number at least the arg's own value; at most 5 fields; the result must pass `parse_conditions` and `conditions_hold` on the row itself. `--llm` uses `OpenAICompatible.from_env()` (the same `VETO_ASSIST_LLM_*` variables); a missing variable is a usage error (exit 2).

- [ ] **Step 1: Failing tests** with a fake `LlmClient`: a good reply fills the conditions and a following `propose` yields a suggestion; a field that is not in the args, an `arg_equals` value that differs from the call's, a ceiling below the call's value, an extra key, text that is not JSON, CEL pasted in a value, an exception from the client: each returns `None` and the decision stays unscoped (so `propose` says "no scope"); what was sent to the model contains the reason and field names but none of the arg values; without `--llm` the client is never constructed.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS; gates.
- [ ] **Step 5:** `git commit -m "feat: optionally read an admin's reason into scope conditions"`.

### Task 7: End-to-end check, docs and progress

**Files:**
- Create: `tests/test_done_when_suggestions.py`
- Modify: `docs/DECISIONS.md` (D-047 to D-050), `README.md` ("Rule suggestions"), `PROGRESS.md`

- [ ] **Step 1:** The roadmap's done-when as one test over real HTTP on both stores: the damaged-item example from `future_plans.md`. Active rules: `refund-large-needs-approval` (held above 100, narrowing target), `refund-hard-cap` (block above 500), `refund-requires-order-lookup`, `repeat-call-loop` shapes as in the starter. Three held refunds (`damaged`, 150, 200, 250, each with backend context `claim.verified: true` and the earlier lookup) are approved with `scope=category`, `arg_max amount=250`, `arg_equals category=damaged`. `generate` (through the library functions with the same inputs the CLI uses) produces one narrow suggestion; its gates all passed; `show` lists the three decisions. Accept is refused before shadowing (`shadow_not_clean`); after `shadow` and 20 checks of traffic (in-scope and out-of-scope calls) accept succeeds; the new version is active; a verified damaged refund of 250 is allowed, and **every counterexample still holds**: 251 held, 0 and -1 as before, 500+ blocked, another category held, no `claim` held, the same call twice held, an unverified claim held. Expected: PASS.
- [ ] **Step 2:** Real run: `veto serve` on Postgres with both tokens; approve three held calls with `veto approvals approve --scope category`; `veto suggestions generate --traces ...`; `show`; try `accept` (refused); `shadow`; drive traffic; `accept`; then check the counterexamples with `veto test --feedback --counterexamples --baseline <old rules>`. Record the output in PROGRESS.md.
- [ ] **Step 3:** Write D-047 to D-050 (from the Decisions section), the README section and the PROGRESS entry (checked, rulings, limits, your steps). Run `make lint typecheck test sdk-test validate replay`; read each result.
- [ ] **Step 4:** `git commit -m "docs: rule suggestion decisions, README and progress"`.
