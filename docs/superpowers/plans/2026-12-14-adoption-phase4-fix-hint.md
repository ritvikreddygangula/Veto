# Phase 4: A next step on a rule (`fix:`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** a blocked agent is told what to do next ("call lookup_order first"), so it recovers on its own instead of giving up.

**Architecture:** a rule may carry `fix: {tool, hint}`. It travels with the violation (engine, stored call, `/v1/check`, admin receipt) and the SDK's `for_model()` turns it into a "Next step" sentence. Nothing in evaluation changes: `fix` is data on a violation.

**Tech Stack:** Python 3.12, FastAPI, PyYAML, both stores, `veto-guard`.

**Spec:** [2026-12-14-adoption-roadmap.md](2026-12-14-adoption-roadmap.md), Phase 4.

## Global Constraints

- Rule text changes change the policy version: expected. `starter.yaml` exists twice (`src/veto/starter/`, `policies/`); a test pins them identical.
- The SDK stays `httpx`-only and never imports `veto`; it must still read answers from a server without `fix`.
- API errors: never 422; a violation JSON gains `fix` only when the rule has one, so existing consumers see no change.
- `make lint typecheck test sdk-test` green before each commit; no Claude co-author line; the user pushes and merges.
- Stored calls written before this change still load, in both stores.

## Rulings

- Shape: `fix: {tool: <name>, hint: <text>}`, at least one of the two. `tool` matches the SDK tool-name pattern `^[A-Za-z0-9_.:-]{1,128}$`; `hint` is one line, at most 300 characters. Unknown keys inside `fix` are errors.
- Only a real violation carries `fix`; a violation caused by a rule erroring (`error: true`) does not, because the next step would not address the failure.
- For a blocked call that has a fix, the SDK's advice changes from "do not retry" to "take the next step, then try again; if you cannot, tell the user". A held call keeps "do not retry" (a person decides).

## Review Focus

1. A malformed `fix` (not a mapping, empty, unknown key, bad tool name, over-long or multi-line hint) is a clear `PolicyError`, never dropped silently.
2. Calls stored before this change load in both stores; the SDK reads an answer without `fix`.
3. Changing only `fix` changes the version and shows in `diff` as a `fix` change, so a locked rule's fix cannot be edited unseen.
4. A rule error never carries a fix; shadow, replay and observe mode are unaffected.
5. A hint cannot smuggle a second paragraph into what the model reads (one line, length cap).

### Task 1: The rule field
**Files:** Modify `src/veto/policy/models.py`, `loader.py`, `dump.py`, `diff.py`; Test `tests/policy/test_fix_hint.py`.
**Interfaces:** Produces `Fix(tool: str = "", hint: str = "")` (frozen) and `Policy.fix: Fix | None = None`; `Fix.as_dict() -> dict[str, str]` omits empty values.
- [ ] Tests: loads `fix` with both, tool only, hint only; rejects non-mapping, empty mapping, unknown key, bad tool name, over-long hint, newline in hint (Review Focus 1, 5); dump then load round-trips; a `fix`-only change changes the version and `diff_policies` reports `("fix",)` (3); rules without `fix` dump byte-identically to today.
- [ ] Red, implement, green, commit `feat: fix hint on rules`.

### Task 2: Carry it on the violation
**Files:** Modify `src/veto/engine/types.py`, `engine.py`, `src/veto/api/models.py`, `src/veto/state/postgres.py`, `src/veto/api/admin_calls.py`; Test `tests/engine/test_violation_fix.py`, `tests/state/test_violation_fix_store.py` (both stores via `make_store`), `tests/api/test_check_fix.py`.
**Interfaces:** `Violation.fix: dict[str, str] | None = None`; violation JSON has `"fix"` only when set.
- [ ] Tests: a violation from a rule with a fix carries it; an errored rule's violation has none (4); `/v1/check` shows `fix` only where set and the exact old keys otherwise; a stored call round-trips `fix` in both stores and a record written without it loads (2); the admin receipt shows it; shadow and replay suites stay green (4).
- [ ] Red, implement, green, commit `feat: carry the fix on violations`.

### Task 3: SDK
**Files:** Modify `sdk/python/veto_guard/client.py`, `errors.py`, `__init__.py`; Test `sdk/python/tests/test_fix_hint.py`.
**Interfaces:** `Violation.fix: Fix | None = None` (SDK `Fix(tool, hint)`); `for_model()` appends "Next step: call lookup_order. Look up this order first." once per distinct fix.
- [ ] Tests: parsed from an answer with and without `fix`; text for tool+hint, tool only, hint only; blocked advice says to take the next step then retry, held advice is unchanged; two violations with the same fix print it once; MCP proxy and tool-loop results include it.
- [ ] Red, implement, green, commit `feat: sdk next step`.

### Task 4: Starter rules, dashboard, docs, done-when
- [ ] `fix:` on `refund-requires-order-lookup` in both starter files (pin test stays green). Receipt drawer in `src/veto/ui/views/calls.js` shows the next step. README "Rules" section, D-060, PROGRESS. `tests/test_done_when_fix_hint.py`: a refund with no lookup is blocked with a fix naming `lookup_order`, and `for_model()` says so. Bump `veto-guard` to 0.5.0 and `veto-server` stays. Full gates, a Postgres run, a live check with the local Ollama chat demo (model calls `lookup_order` after one block), self-review.
