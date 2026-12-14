# Adoption phase 2: see what is happening (dashboard)

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Branch `feat/dashboard`, off main (phase 1 is merged). Steps use checkbox syntax. Invoke `superpowers:using-superpowers` at the start. Invoke the `awwwards` skill before Task 4 and `jury` before the PR (see Task 4 and 6).

**Goal:** a person who never opens a terminal can approve a held refund with the context they need to decide, open any call's receipt, see rules and suggestions, and roll a rule back, all from a browser page served by `veto serve`.

**Architecture:** new admin read endpoints (calls list, receipt, user history on held calls, hints) over the existing stores, then a static dashboard (HTML, CSS, vanilla JS, no build step) shipped inside the wheel at `src/veto/ui/` and served at `/ui` by the same app, same origin. The dashboard only calls the existing `/v1/*` admin API.

**Tech stack:** FastAPI + Starlette static responses, stores in `src/veto/state/`, `veto.learn.propose` for hints, vanilla JS.

**Spec:** [2026-12-14-adoption-roadmap.md](2026-12-14-adoption-roadmap.md) Phase 2, and [plans-12-14.md](plans-12-14.md) items 1 and 2 (the open questions there are ruled on below).

## Global Constraints

- Admin routes need the bearer token; never 422 (400 `invalid_request`); 409 for conflicts (roadmap rule 5).
- The page never renders server data as HTML: text nodes only (tool names and args are chosen by the agent). A test greps every `src/veto/ui/*.js` for `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write` and `eval`.
- CSP on every `/ui` response: `default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`. So: no inline styles or scripts, no CDN, fonts bundled.
- The admin token lives in `sessionStorage`, is sent only as an `Authorization` header to the same origin, and is never put in a URL.
- `/ui` itself carries no data and needs no token (it is static files); every number on it comes from authenticated API calls.
- Hosted-ready (roadmap rule 4): new store methods take their scope from the store, no module-level state.
- Postgres tests: `VETO_TEST_DATABASE_URL=postgresql://veto@127.0.0.1:54329/veto_test`. New test basenames unique.

## Rulings made in this plan (the open questions from plans-12-14.md)

- **Who is the user:** the string at `context.user_id`, set by the customer's backend over the trusted-context channel (`VETO_CONTEXT_TOKEN`). Never read from `args`. No `user_id` means no history panel, not an error.
- **History window and shape:** the same user's calls in the last 7 days (constant `HISTORY_DAYS = 7`, query param `days` 1..90), any tool, newest first, capped at 50 rows. The panel shows counts for the held tool (total, allowed, held, denied, blocked), the sum of a numeric `args.amount` when every row has one, and the 5 most recent calls (tool, decision/status, arguments, time).
- **Rules can use it too:** not in this phase. A `user` history in CEL is a new engine input and its own spec.
- **Privacy:** history rows contain arguments and context, returned only on admin routes, as `/v1/approvals` already does. `VETO_FEEDBACK_REDACT` paths are applied to history `args` and `context` as they are to feedback.
- **Repeated decisions (item 2):** a *hint* is a `propose()` result (the existing proposer from feature 7) computed from stored feedback with no trace gate, shown as "you approved N similar calls; this rule change would stop holding them", with the CEL diff and the command that gates and tests it (`veto suggestions generate --traces ...`). It is never applied from the dashboard: the existing suggestion lifecycle (generate with traces, shadow, accept) is the only way a rule changes. Threshold: `min_agree` default 3, query param.

## Review Focus

- A user id that is not a string (number, object) is ignored, not matched loosely.
- History never includes the held call itself, and never another user's calls (exact match, no prefix or case folding).
- `before` cursor on the calls list is stable when two calls share a timestamp (order by `call_id`, which is a ULID).
- The dashboard works with the token wrong (clear message, no stack, token cleared), with the server down (banner, retry), and with 0 rows (designed empty states).
- Every control is reachable and operable with the keyboard; focus is visible; contrast passes AA; `prefers-reduced-motion` turns motion off.
- CSP blocks everything inline: the page must work with the header on (test in a real browser and read the console for violations).

---

### Task 1: Calls list and receipt

**Files:** Modify `src/veto/state/{base,memory,postgres}.py`, `tests/api/fake_store.py`, `src/veto/api/app.py`, `src/veto/api/models.py`. Create `src/veto/api/admin_calls.py`. Tests: `tests/state/test_search_calls_store.py` (both stores, `make_store`), `tests/api/test_admin_calls_api.py`.

**Interfaces:**
- Produces `Store.search_calls(*, tool: str | None = None, decision: str | None = None, status: str | None = None, run_id: str | None = None, before: str | None = None, limit: int = 50) -> list[CallRecord]`: newest first (order `call_id DESC`), `before` returns rows with `call_id < before`, `limit` 1..500.
- `GET /v1/admin/calls?tool&decision&status&run_id&before&limit` (admin) → `{"calls": [call_summary...], "next": "<call_id>" | null}`; `call_summary` = `call_id, run_id, tool, args, decision, observed, status, created_at, violations[{policy_id,message}]`.
- `GET /v1/admin/calls/{call_id}` (admin) → the receipt: summary fields plus `agent_id`, `policy_version`, `latency_us`, `context`, `result`, `reviewer`, `review_reason`, `reviewed_at`, `shadow`, and `run_before`: the earlier calls of the run (`seq`, tool, args, decision, status) in order. 404 `not_found` for an unknown id.

- [ ] **Step 1: tests (RED).** Store: `test_search_orders_newest_first`, `test_search_filters_each_field`, `test_search_before_cursor_pages_without_gaps_or_repeats` (3 calls in the same microsecond), `test_search_limit_is_applied`. API: `test_list_needs_the_admin_token`, `test_list_filters_and_returns_next_cursor`, `test_bad_limit_is_400_invalid_request`, `test_receipt_has_run_before_and_review_fields`, `test_receipt_of_unknown_call_is_404`, `test_receipt_shows_observed_decision`.
- [ ] **Step 2:** run, expect FAIL (`search_calls` missing / 404 route).
- [ ] **Step 3:** implement store methods (Postgres: parametrised `WHERE` built from fixed fragments, `ORDER BY call_id DESC LIMIT`); fake store; routes in `admin_calls.py` registered from `create_app`.
- [ ] **Step 4:** run the new tests on both stores, then `make lint typecheck test sdk-test`. **Commit** `feat: admin calls list and receipt`.

### Task 2: Who is asking, and what they did before

**Files:** Modify stores (+ fake), `src/veto/api/app.py`, `src/veto/api/models.py` (`approval_json`). Create `src/veto/api/history.py`. Tests: `tests/state/test_user_history_store.py`, `tests/api/test_user_history_api.py`.

**Interfaces:**
- Produces `Store.calls_for_user(user_id: str, since: datetime, exclude_call_id: str | None = None, limit: int = 50) -> list[CallRecord]` (exact match on `context->>'user_id'`, newest first).
- `history.summarize(rows: list[CallRecord], tool: str) -> dict`: `{"days": int, "tool": str, "counts": {"total", "allowed", "held", "denied", "blocked"}, "amount_total": float | None, "recent": [{call_id, tool, decision, status, args, created_at}] (5)}`. `held` counts calls with status `pending_approval`, `denied` status `denied`, `blocked` decision `block`, `allowed` the rest of allow/approved. Only calls of the held tool are counted; `recent` is any tool.
- `GET /v1/approvals` items gain `agent_id` and `user_history: summary | null` (null when no string `context.user_id`). `?days=` (1..90, default 7) applies. The receipt route (Task 1) gains the same `user_history`.

- [ ] **Step 1: tests (RED).** Store: `test_matches_user_id_exactly` (`u1` vs `u10`, `U1`), `test_excludes_the_given_call`, `test_ignores_other_users_and_older_calls`, `test_non_string_user_id_never_matches`. API: `test_held_refund_shows_third_refund_this_week` (3 refunds by `u1`, the 3rd held: `counts.total == 3`), `test_no_user_id_means_null_history`, `test_history_applies_the_redaction_paths`, `test_history_does_not_include_the_held_call`, `test_bad_days_is_400`, `test_approvals_items_carry_agent_id`.
- [ ] **Step 2:** run, expect FAIL. **Step 3:** implement (Postgres: `context ->> 'user_id' = %s AND jsonb_typeof(context -> 'user_id') = 'string' AND created_at >= %s`, index `calls ((context ->> 'user_id'), created_at)` in migration `010_user_history.sql`). **Step 4:** gates, **commit** `feat: user history on held calls`.

### Task 3: Hints from repeated decisions

**Files:** Create `src/veto/api/hints.py`. Modify `app.py`. Tests: `tests/api/test_hints_api.py`.

**Interfaces:**
- Consumes `veto.learn.propose.propose(rows, active, min_agree=...)` and the feedback rows `GET /v1/feedback` already returns.
- `GET /v1/admin/hints?min_agree=3` (admin) → `{"hints": [{"tool", "rule_id", "template", "outcome", "count", "feedback_ids", "diff": {...}, "next_step": "veto suggestions generate --traces <your traces> --tool <tool>"}], "skipped": [{"tool","reason"}]}`. Same shapes as `Proposal`/`Skipped` serialised the way `POST /v1/suggestions` already does (read `suggestions.py` for the diff helper; do not duplicate it).
- No hint when decisions conflict (the proposer already skips those).

- [ ] **Step 1: tests (RED):** `test_three_matching_approvals_make_one_hint`, `test_two_is_not_enough_and_says_so_in_skipped`, `test_conflicting_decisions_make_no_hint`, `test_hint_never_changes_the_rules` (active version identical after the call), `test_hints_need_the_admin_token`, `test_min_agree_is_validated`.
- [ ] **Step 2 to 4:** implement, gates, **commit** `feat: hints from repeated admin decisions`.

### Task 4: The dashboard shell, design system, and `/ui`

**Before any code:** invoke the `awwwards` skill and follow its process: concept and art direction, then type, colour, motion, layout. Also read `frontend-design` and `impeccable` for the critique pass. Record the direction in `src/veto/ui/DESIGN.md` (one page: concept, palette with contrast ratios, type scale, spacing, motion rules, the empty-state voice). Ruling to repeat in `docs/DECISIONS.md`: the skill's default is Next.js, but the dashboard ships in the Python wheel, so it is static files; fonts are bundled `woff2` (subset, OFL licence file included), no CDN.

**Files:** Create `src/veto/ui/{index.html,app.css,tokens.css,app.js,api.js,dom.js,views/*.js,fonts/*}`, `src/veto/api/ui.py`. Modify `app.py`, `pyproject.toml` (wheel includes `src/veto/ui`). Tests: `tests/api/test_ui_serving.py`, `tests/test_ui_static_rules.py`, `tests/test_ui_in_wheel.py`.

**Interfaces:**
- `register_ui(app: FastAPI) -> None` mounts `GET /ui` and `GET /ui/{path}` (only files inside `src/veto/ui`, no `..`, no directory listing), sets the CSP above plus `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-cache`. `GET /` redirects to `/ui` (307).
- `dom.h(tag, props, ...children)`: text-only builder (children are strings or nodes; strings become text nodes).
- `api.call(method, path, body?)`: adds the bearer header from `sessionStorage`, parses the error envelope, on 401 clears the token and routes to the sign-in view, on network failure raises a `ServerDown` that the shell shows as a banner with retry.

- [ ] **Step 1: tests (RED):** `test_ui_serves_index_with_the_csp`, `test_ui_blocks_path_traversal` (`/ui/../app.py`, `%2e%2e`), `test_ui_serves_only_known_types_with_the_right_content_type`, `test_root_redirects_to_ui`, `test_no_ui_file_uses_dangerous_dom_apis`, `test_no_ui_file_has_inline_style_or_script_or_remote_url`, `test_ui_files_are_in_the_built_wheel`.
- [ ] **Step 2:** run, expect FAIL.
- [ ] **Step 3:** design, then build the shell: sign-in view (token field, what it is, where to find it: the `.env` that `veto init` wrote), top bar with server status and mode (`enforce` / `observe`, from a new unauthenticated-safe field on `/healthz`: `{"status","mode"}`, one more test), left navigation (Held, Calls, Rules, Suggestions), empty states, loading skeletons, error banner. Responsive from 360 px.
- [ ] **Step 4:** gates; open `/ui` in a real browser with the CSP on and read the console (no violations). **Commit** `feat: dashboard shell at /ui`.

### Task 5: The views

**Files:** `src/veto/ui/views/{held,calls,rules,suggestions}.js` and css. No new server code.

- [ ] **Held:** a card per held call: tool, arguments as readable chips, the rule's reason, who asked (`agent_id`, `user_id`), the user-history panel (counts, amount total, last five calls) with the repeat count in plain words ("3rd refund from this user in 7 days"), a reason field, Approve, Approve all like this (category scope with the conditions the card offers, as the console does), Deny. Polls every 4 s without losing a half-typed reason. After a decision the card leaves with a short, reduced-motion-safe transition and a toast naming what happened.
- [ ] **Calls:** filter bar (tool, decision, status, run), table newest first with "Load more" (`next` cursor), a "would have been blocked" mark for observed calls, and a receipt drawer: rule that fired, `run_before` timeline, decision, approval (who, why, when), shadow result, result.
- [ ] **Rules:** active version, version list with author and time, diff between a version and the active one, Activate and Roll back with a confirmation that states what changes, a shadow candidate panel.
- [ ] **Suggestions:** the suggestion list (status, scope in words, shadow evidence), Accept and Reject, the auto-activation setting per tool with its limits, activations and rollbacks; and the **Hints** strip from Task 3 with the exact command to test a hint.
- [ ] **Check against the live API** with the realistic seed below, in a real browser, at 1440 px and 390 px, keyboard-only pass, then `jury` on `/ui` and work the ranked fix list. Screenshots go in `demonstration/phase2/` (git-ignored).
- [ ] **Commit per view:** `feat: dashboard held view`, `... calls view`, `... rules view`, `... suggestions and hints`.

**Seed for realistic demo data:** `demonstration/seed_dashboard.py` (git-ignored, not shipped) posts a support team's morning to a running server: about 60 calls from 6 named customers across `issue_refund`, `lookup_order`, `send_email`; one customer on their 3rd damaged refund in a week; a held call from a context-less agent; one observed block; four approvals of small damaged refunds so a hint appears.

### Task 6: Done-when, docs, how to see it

**Files:** `tests/test_done_when_dashboard.py`, `README.md` (Dashboard section), `docs/DECISIONS.md` (D-057 dashboard is static and bundled; D-058 history and hints rulings above), `PROGRESS.md`, `demonstration/what-changed.html` updated with a Phase 2 card.

- [ ] **Done-when test (API level, both stores):** seed a user with two earlier refunds, send a third that is held; `GET /v1/approvals` shows `user_history.counts.total == 3` and the amount sum; approve it with a reason; `GET /v1/admin/calls/{id}` shows the reviewer, reason and `run_before`; three matching approvals appear as one hint and the rules are unchanged; roll back a rule version through the endpoints the Rules view uses.
- [ ] **Gates:** `make lint typecheck test sdk-test`, the Postgres run, `uv build` and `scripts/smoke_wheel.py` (the wheel serves `/ui`: extend the smoke script to fetch `/ui` and check the CSP header).
- [ ] **Whole-branch review** (`code-review`, self-review unless the user asks for a subagent), then `superpowers:finishing-a-development-branch`. **Report** in the roadmap's four parts, with a page to open.

## Manual steps only the user can do

1. Push `feat/dashboard`, open the PR, merge.
2. Releasing the dashboard needs a version bump in `pyproject.toml` (0.2.0) merged to main; the existing publish-server workflow does the rest after your approval.
