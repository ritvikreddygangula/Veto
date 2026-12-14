# Adoption phase 1: start in 2 minutes

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (or subagent-driven-development). Steps use checkbox syntax. Branch: `feat/easy-start`, off latest `main`.

**Goal:** `uvx --from veto-server veto init`, then `veto serve`, then a 4-line Python snippet shows a bad call blocked and recorded. And a switch (`VETO_MODE=observe`) that records decisions without ever blocking.

**Architecture:** Observe mode is applied in the API layer's `decide` callback, so engine, rules and stores keep one meaning of "decision". The stored call keeps what the rules said in a new nullable `observed_decision` column; its `decision` becomes `allow`. Packaging moves the starter rules into the wheel and renames the distribution; the CLI gains `init`.

**Tech stack:** FastAPI app in `src/veto/api/app.py`, stores in `src/veto/state/`, migrations `src/veto/state/migrations/`, CLI `src/veto/cli.py`, hatchling, GitHub Actions.

**Spec:** [2026-12-14-adoption-roadmap.md](2026-12-14-adoption-roadmap.md), Phase 1.

## Global Constraints

- `VETO_MODE` values: `enforce` (default) or `observe`. Anything else exits 2 naming the value.
- Observe mode never creates an approval, never blocks, never changes `warn`.
- Distribution name `veto-server`; console scripts `veto` and `veto-server` (both `veto.cli:main`). PyPI `veto` is someone else's project (v0.15.2); `veto-server` was free on 2026-12-14. Re-check before the first publish; if taken, stop and ask.
- Existing import name stays `veto`. SDK `veto-guard` is not renamed.
- New test files need unique basenames. Every Postgres `TRUNCATE ... policy_versions` also lists `shadow_candidates, suggestions, auto_settings, auto_activations` (and the new table if one is added).
- Postgres tests: `VETO_TEST_DATABASE_URL=postgresql://veto@127.0.0.1:54329/veto_test`.

## Review Focus

- Held call in observe mode creates no approval and no webhook (`approval_required` event must not fire).
- `history` and `attempts` in observe mode: an observed-block call counts as run. A test pins it.
- Idempotent replay of a check returns the same observed answer.
- `veto init` run twice does not overwrite; `.env` is mode 0600.
- A wheel built from a clean checkout contains `veto/starter/starter.yaml`.

---

### Task 1: Observe mode

**Files:**
- Create: `src/veto/state/migrations/009_observed.sql`
- Modify: `src/veto/state/{base,memory,postgres}.py`, `tests/api/fake_store.py`, `src/veto/api/app.py`, `src/veto/api/models.py`, `src/veto/cli.py`, `sdk/python/veto_guard/client.py`, `README.md`
- Test: `tests/api/test_observe_mode.py`, `tests/test_cli_observe.py`, store contract test in `tests/state/` (reuse the `make_store` fixture), SDK `sdk/python/tests/test_observed_field.py`

**Interfaces:**
- Produces: `create_app(..., mode: Literal["enforce", "observe"] = "enforce")`; `CallRecord.observed_decision: str | None` (None when the rules and the answer agree); `check_json` adds `"observed": null | "block" | "require_approval"` (always present); SDK `Decision.observed: str | None`.
- Behaviour: in observe mode `/v1/check` returns `decision: "allow"`, `violations` unchanged (so the caller can log them), `observed` set to what the rules decided. `status` of the stored call is `allowed`, never `pending_approval`.

- [ ] **Step 1: Write failing tests** in `test_observe_mode.py`: `test_observe_returns_allow_and_names_what_enforce_would_do` (refund 900 → decision allow, observed block, violations non-empty); `test_observe_holds_nothing` (refund 250: no entry on `GET /v1/approvals`, call status allowed); `test_observe_sends_no_approval_webhook`; `test_warn_is_unchanged_in_observe`; `test_enforce_is_untouched` (observed is null, block still blocks); `test_observed_call_counts_in_history` (observed refund then second check sees it in `history`); `test_replayed_check_returns_the_same_observed_answer`. Store contract test: `observed_decision` round-trips on both stores.
- [ ] **Step 2: Run** `uv run pytest tests/api/test_observe_mode.py -v`. Expected: FAIL (`mode` not accepted).
- [ ] **Step 3: Implement.** Migration adds `observed_decision text null` to calls (Postgres); `CallRecord` and both stores carry it; in `app.py` the `decide` callback, when `mode == "observe"` and the engine says `block` or `require_approval`, returns an allow decision with the same violations and records the original as `observed_decision`. Read `Decision` in `src/veto/engine/types.py` first; if `Decided` cannot carry the extra field, add it there (ledger a ruling).
- [ ] **Step 4: CLI.** `veto serve --mode` / `VETO_MODE`; `_mode()` parses it, bad value exits 2. Tests in `test_cli_observe.py`: default enforce, `observe` passed to `create_app`, bad value exits 2 naming it, same style as `test_a_bad_cors_origin_exits_2_naming_it`.
- [ ] **Step 5: SDK.** `Decision.observed` parsed (absent or null → None); the guard in observe mode runs the tool as today because the decision is allow; on `observed` set it logs a warning "would have been blocked: <message>". Test in `test_observed_field.py`.
- [ ] **Step 6: Run** `make lint typecheck test sdk-test`, then the Postgres run. Expected: all green.
- [ ] **Step 7: README** section "Observe first": 6 lines. **Commit:** `feat: observe mode`.

### Task 2: Package the server as `veto-server`

**Files:**
- Move: `policies/starter.yaml` stays for the repo and Docker; add a copy source of truth at `src/veto/starter/starter.yaml` (one file, `policies/starter.yaml` becomes a symlink or is generated by `make`; pick one, ledger it)
- Modify: `pyproject.toml` (name, scripts, hatch include), `src/veto/cli.py` (`DEFAULT_POLICIES` resolution), `Makefile`
- Create: `.github/workflows/publish-server.yml`
- Test: `tests/test_packaging_starter.py`, `tests/test_cli_zero_config.py`

**Interfaces:**
- Produces: `veto.cli.resolve_policies(arg: str | None, cwd: Path) -> Path`: explicit arg or `VETO_POLICIES` wins; else `./policies` if it exists; else the bundled starter directory (`importlib.resources`). `veto serve` prints which one it chose.

- [ ] **Step 1: Failing tests:** `test_bundled_starter_loads_and_validates` (loads via `load_policies`, zero rules fail); `test_resolve_prefers_explicit_then_cwd_then_bundled`; `test_serve_with_no_policies_dir_uses_the_bundled_starter` (tmp cwd with nothing in it).
- [ ] **Step 2: Run, expect FAIL. Step 3: Implement** the resolver; set `name = "veto-server"`, add `[project.scripts] veto-server = "veto.cli:main"`; make sure the wheel includes the starter.
- [ ] **Step 4: CI proof.** `publish-server.yml` mirrors `publish-sdk.yml` (build on version bump, skip when the version is already on PyPI, tag `veto-server-v<version>`), with a pre-publish job: build the wheel, install it in a fresh venv, run `veto serve` on a random port, hit `/healthz`, and `POST /v1/check` for a refund of 900 expecting `block`. Do not run the publish step from your machine; the user adds the PyPI token (manual step).
- [ ] **Step 5:** `make lint typecheck test sdk-test`. **Commit:** `feat: publish the server as veto-server, starter rules inside`.

### Task 3: `veto init`

**Files:** Modify `src/veto/cli.py`; Create `src/veto/init_cli.py`; Test `tests/test_cli_init.py`.

**Interfaces:**
- Produces: `veto init [--dir .] [--force]`. Writes `policies/starter.yaml` (from the bundled copy) and `.env` containing `VETO_ADMIN_TOKEN=<secrets.token_urlsafe(32)>` (mode 0600). Prints: the serve command, and this snippet with the real URL:
  ```python
  from veto_guard import Veto
  run = Veto("http://127.0.0.1:8080", agent_id="my-agent").start_run()
  @run.guard
  def issue_refund(order_id: str, amount: float): ...
  ```
  Exit codes: 0 done; 1 if a target exists and `--force` is absent (nothing is written, both files named).

- [ ] **Step 1: Failing tests:** `test_init_writes_rules_and_env`, `test_env_file_is_0600`, `test_token_is_random_and_long` (two runs in two dirs differ, ≥ 32 chars), `test_init_refuses_to_overwrite_and_writes_nothing`, `test_force_overwrites`, `test_printed_snippet_names_the_serve_command`.
- [ ] **Step 2: Run, expect FAIL. Step 3: Implement. Step 4:** `make lint typecheck test sdk-test`. **Commit:** `feat: veto init`.

### Task 4: Docker image on GHCR

**Files:** Create `.github/workflows/publish-image.yml`; Modify `Dockerfile` only if the smoke run needs it; README "Deploying".

- [ ] **Step 1:** on tag `veto-server-v*`, build with the existing `Dockerfile`, run the container, wait for `/healthz`, check a refund of 900 is blocked, then push `ghcr.io/<owner>/veto:<version>` and `:latest`. Pushing needs the repo's `GITHUB_TOKEN` with `packages: write`; nothing for the user to add.
- [ ] **Step 2:** Validate the workflow locally with `actionlint` if installed, else by reading it; the first real run happens on the user's first tag (manual step).
- [ ] **Step 3: Commit:** `ci: publish the image`.

### Task 5: Done-when test

**Files:** Test `tests/test_done_when_easy_start.py`.

- [ ] In a temp dir: run `veto init`, start the server in a thread with the generated `.env` token and the written rules, then with the SDK: refund 900 without lookup is blocked; then restart with `mode="observe"` and the same call is allowed with `observed == "block"`, and the held refund creates no approval. Name the test after the roadmap sentence it proves.
- [ ] `make lint typecheck test sdk-test`, Postgres run, update `PROGRESS.md` and `docs/DECISIONS.md` (D-055 observe mode: where it is applied and why history counts observed calls; D-056 package name). **Commit:** `docs: easy-start progress`.

## Phase protocol

Start: invoke `superpowers:using-superpowers`, re-read Global Constraints and Review Focus above, branch `feat/easy-start` off latest `main`. End: after `superpowers:verification-before-completion` and a whole-branch `code-review`, report in the roadmap's four parts (what changed, how to see it with commands I ran first, what only the user can do, what was not covered). For this phase "how to see it" is: `veto init` in an empty folder, `veto serve`, the 4-line snippet, then `VETO_MODE=observe` and the same call.

## Manual steps only the user can do

1. Add the PyPI token for `veto-server` (trusted publisher or secret, same way as for `veto-guard`).
2. Push `feat/easy-start`, open the PR, merge; then tag `veto-server-v<version>` to publish the package and the image.
3. Confirm the name `veto-server` is still free on PyPI before the first tag.
