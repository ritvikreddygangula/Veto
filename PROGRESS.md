# Veto Progress

Running record of what has been done, decided, and what comes next. Update it at the end of every session and every branch. Append to the log at the bottom; never delete old entries.

## How to resume in a new session

If the chat is lost, start a new Claude Code session in this repo and say:

> Read `PROGRESS.md`, then `docs/BUILD_SPEC.md` (the spec) and `docs/superpowers/plans/2026-11-29-veto-roadmap.md` (the process). Continue from "Next step".

Then check where the code actually is:

```bash
git status
git branch -a
git log --oneline -15
```

Key files:

| File | What it is |
|---|---|
| `PROGRESS.md` | This file. Current state, decisions, and a log of what happened |
| `docs/BUILD_SPEC.md` | The build spec: what to build and the acceptance criteria |
| `docs/superpowers/plans/2026-11-29-veto-roadmap.md` | The process: branches, lanes, skills, summary format, your manual steps |
| `docs/superpowers/plans/<date>-<topic>.md` | The detailed plan for each branch, written when that branch starts |
| `docs/DECISIONS.md` | Design decisions with reasons (created on the first branch) |
| `docs/explainer/veto-explained.html` | Local copy of the explainer page. The live version is https://claude.ai/artifact/4QHrMTWCqEBMPb4sdsZNfF |
| `CLAUDE.md` | Hard rules for Claude. Currently: never merge to main |

## Current state

- **Phase:** learning-policies roadmap (`docs/superpowers/plans/2026-12-10-learning-policies-roadmap.md`), feature 4 of 8, `feat/policy-versions`, built and checked, waiting for you to push and merge. Features 1 to 3 are merged (PR #14, #15, #16). The product page work (`feat/demo-ui`, checklist item 6 below) is still waiting on your Cloudflare setup.
- **Current branch:** `feat/policy-versions` (not pushed).
- **Next step:** after you merge, feature 5, `feat/trusted-context`: write its plan with superpowers:writing-plans and wait for your OK. No SDK change in this feature, so nothing to publish.
- **Blocked on:** nothing for rule versions. The Cloudflare secrets (item 6) for the product page.

## Release checklist (yours)

`veto-guard` is published by `.github/workflows/publish-sdk.yml` through PyPI Trusted Publishing, so no API token exists anywhere. Version 0.1.0 is live on PyPI (checked 2026-12-03 by installing it in a clean environment). For the next release, bump the version in `sdk/python/pyproject.toml` and `veto_guard/__init__.py` and merge. Since 2026-12-10 the merge starts the publish: approve it in the Actions tab, and the workflow tags the commit `veto-guard-v<version>` itself. Merges that change the SDK without a new version publish nothing. Step 4 below is how 0.1.0 went out, before this.

1. [x] **PyPI pending publisher** (pypi.org, Publishing, with 2FA on). Fill in:
   - Project name: `veto-guard`
   - Owner: `ritvikreddygangula`
   - Repository: `Veto`
   - Workflow: `publish-sdk.yml`
   - Environment: `pypi`

   The name is not reserved until the first publish succeeds.
2. [x] **GitHub environment:** in the repo, go to Settings, then Environments, then New environment, and name it `pypi`. Under protection rules, add yourself as a Required reviewer, so every publish waits for your approval.
3. [x] **Merge** `perf/benchmarks-packaging`, so the workflow is on `main`.
4. [x] **Publish:**
   ```bash
   git checkout main && git pull
   git tag veto-guard-v0.1.0 && git push origin veto-guard-v0.1.0
   ```
   Then approve the run in the Actions tab. The workflow fails if the tag doesn't match `sdk/python/pyproject.toml`'s version, if the SDK tests fail, or if the wheel contains anything besides `veto_guard`. Check the result with `pip install veto-guard`, or with `uv run --with veto-guard --no-project -- python -c "import veto_guard; print(veto_guard.__version__)"`.
5. [ ] **Tag the whole project:** `git tag -a v0.1.0 -m "Veto 0.1.0" && git push origin v0.1.0`.
6. [ ] **Publish the product page** at https://veto.ritvikreddy.dev. Decided 2026-12-04: a static page on a public link, and no public Veto server, because the API has no authentication. Moved from GitHub Pages to Cloudflare on 2026-12-06, at your request.
   - `ritvikreddy.dev` must be an active zone in your Cloudflare account (its nameservers point at Cloudflare). If a DNS record named `veto` already exists there, delete it; the deploy creates its own.
   - Cloudflare, My Profile, API Tokens, Create Token, template **Edit Cloudflare Workers**. Account: yours. Zone: `ritvikreddy.dev`. Add the permission Zone, DNS, Edit (so the deploy can make the `veto` record). Copy the token.
   - Your Account ID: Cloudflare dashboard, Workers & Pages, right-hand side.
   - GitHub repo, Settings, Secrets and variables, Actions, New repository secret: `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID`.
   - Optional: Settings, Environments, `cloudflare`, add yourself as a required reviewer, so each publish waits for you.
   - Merging `feat/demo-ui` publishes it through `.github/workflows/site.yml`. The first deploy creates the Worker `veto-site`, the DNS record and the certificate. The certificate can take a few minutes.
   - Optional: add the link to the repo's About box. GitHub Pages is not used, so leave it off.

## Branch status

| Part | Branch | Status | Pushed | Merged |
|---|---|---|---|---|
| 0 | `chore/project-scaffold` | done | yes | yes (PR #1) |
| 1 | `feat/policy-engine` | done | yes | yes (PR #2) |
| 2 | `feat/check-api` | done | yes | yes (PR #3) |
| 3 | `feat/trace-replay` | done | yes | yes (PR #4) |
| 4 | `feat/python-sdk` | done | yes | yes (PR #5) |
| 5 | `feat/postgres-store` | done | yes | yes (PR #6) |
| 6 | `feat/eval-loop` | done | yes | yes (PR #7) |
| 7 | `perf/benchmarks-packaging` | done | yes | yes (PR #8) |
| 8 | `test/mcp-e2e` | done | yes | yes (PR #9) |
| 9 | `feat/demo-ui` | done | no | no |

## Working rules agreed so far

- Python end to end, not Go. You know Python and must be able to defend every line.
- One branch per Part, with `type/topic` names. "Part N" never appears in branch names or commit messages.
- Small commits. Each one does one thing and passes the tests. History stays linear.
- Claude never pushes and never merges to `main` (`CLAUDE.md`). You push each branch and merge it.
- Parallel agents only where the work is truly independent, as listed per Part in the roadmap.
- Superpowers skills at each step. The awwwards skill is used for the demo UI.
- Every branch ends with a short summary (about 25 lines) and a list of your manual steps.
- No made-up numbers. Every metric names the command that produced it.

## Open questions

- [x] `docs/` was git-ignored. Decided 2026-11-29: track all of `docs/` (spec, roadmap, plans, decisions, eval log, benchmarks, explainer). The ignore rule is removed from `.gitignore`.
- [x] License: MIT (default, no objection). `LICENSE` committed.
- [x] `origin` is https://github.com/ritvikreddygangula/Veto.git (already set).

## Measured numbers

Only real measurements, with the command, date and hardware.

- Memory store check, no engine, 1000 calls in the run: 0.72 ms (was about 10.5 ms before removing per-check deep copies) | command: an ad hoc timing script on `MemoryStore.check` | date: 2026-11-29 | hardware: Apple M5, 24 GB, Python 3.12.11
- Worst case found in review: 12 checks of about 1 MB each in one run. Check latency grew from 0.28 s to 2.38 s, and a check in another run waited 2.44 s | command: the reviewer's probe script | date: 2026-11-29 | hardware: same. See D-019.

- Engine evaluate, starter policies, empty history: median 10.7 µs | command: `make bench` | date: 2026-11-29 | hardware: Apple M5, 24 GB, macOS 27.2.1, Python 3.12.11
- Engine evaluate, starter policies, 100 history entries: median 554 µs | same command, date and hardware. About 70% of it is converting history for CEL on every check, so this is the first thing to optimize.

## Log

### 2026-11-29: Planning

- Read the original spec (`docs/BUILD_SPEC.md`, Go version, 847 lines). Built the explainer page with a live simulator of the five starter policies.
- Found a labeling bug in the spec: a refund of exactly 500.0 was listed as benign (allow), but the approval policy fires above 100.0. Fixed the label to `require_approval`, and the spec keeps a note about it.
- Switched the whole project from Go to Python (D-008).
- Checked that Google has an official CEL library for Python: `cel-expr-python` 0.1.4, released 2026-11-06, maintained by the CEL team and built on their C++ engine. Read its type stubs: it supports map and list types, timestamps and `datetime`, and compile-once evaluation. It has no evaluation timeout or cost limit, so the spec drops the 50 ms timeout and logs slow evaluations instead (D-009).
- Rewrote the spec for Python: FastAPI, pydantic, psycopg 3, hypothesis, pytest-benchmark, uv, ruff, mypy.
- Added Part 8 (a real MCP end-to-end test: a guarded MCP server plus a real MCP client) and Part 9 (a demo UI built with the awwwards skill).
- Wrote the roadmap with branch names, parallel lanes, the skills per step, the summary format, and your manual steps per Part.
- Added five edge cases to test (Review Focus in the roadmap): int vs float amounts, concurrent idempotent retries, a double result report, deeply nested JSON, and odd return types in the SDK.
- Removed `docs/` from `.gitignore` (your call: track everything). Added `PROGRESS.md` (this file) as the running record.
- Nothing is committed yet. All of this goes into the first commit on `chore/project-scaffold`.

### 2026-11-29: Project scaffold (`chore/project-scaffold`)

- Built the Python package skeleton (src layout, uv, hatchling, Python 3.12.11 managed by uv), the MIT license, the `veto` CLI (`serve` works, while `validate` and `test` print "not implemented yet" and exit 2), `GET /healthz`, JSON logging, the Makefile, GitHub Actions CI, `docs/DECISIONS.md` (D-001 to D-010), the folder layout and the README.
- Confirmed that `cel-expr-python` 0.1.4 installs and evaluates on macOS arm64. `uv.lock` also has Linux x86_64 wheels for CI.
- Rulings made:
  - uvicorn 0.55 re-raises SIGTERM after a graceful shutdown, so the exit status is 143. Kept as is (D-010).
  - ruff 0.17 reformats Python code blocks inside Markdown, so `docs/` is excluded from ruff.
- The whole-branch review found no critical issues. Fixed four:
  - logging crashed on tuple keys, cycles or NaN
  - no warning was printed when binding a non-loopback address
  - an empty `VETO_ADDR` broke startup
  - a bind failure exited with code 3, but the CLI only defines 0, 1 and 2
- Deferred minors, worth picking up later:
  - log extras can overwrite core fields
  - bracketed IPv6 in `--addr` is not handled
  - `make install` should use `uv sync --locked`
  - the remaining spec folders get created by the branches that need them
- The per-request JSON access log moved to `feat/check-api`, where the API middleware lives.
- Verified: `make lint typecheck test` gives ruff clean, mypy clean, 31 passed (including 3 subprocess integration tests).

### 2026-11-29: Policy engine (`feat/policy-engine`)

- Built:
  - `veto.policy`: YAML loading and validation, with errors naming the file and policy id, and the policy version hash
  - `veto.engine.cel`: the only module that touches cel-expr-python
  - `veto.engine.Engine`: compiles once and evaluates calls against run history, never raising
  - `policies/starter.yaml`, identical to spec 8.2
  - the `veto validate` command, a Hypothesis property test (200 examples locally, 2000 in CI), and a benchmark baseline
- Ran in parallel: Lane A (loader) and Lane B (CEL adapter) ran as separate agents in their own worktrees, and the engine task followed. Each lane got its own review, and the whole branch got a final review.
- Library facts found and recorded:
  - D-011: int and double compare natively, so no normalization
  - D-012: missing keys come back as ERROR values
  - D-013: nested datetimes need protobuf Timestamps, so `protobuf` is now a dependency
  - D-009 update: there is a fixed per-expression iteration budget of about 10,000 steps, which fails closed
- Safety fixes from reviews:
  - NaN in call args is refused, because it slipped past `amount > 500.0` (D-014)
  - an oversized int in past calls no longer fails every later call in the run (D-015)
  - a duplicated YAML key inside a policy is an error, because it could silently turn block into warn
  - ids with a trailing newline are rejected
  - deep nesting, permission errors and extreme dates give clean errors
- Known blemish: commit a65e8bc passes the tests but not mypy (missing protobuf stubs). The next commit fixes it, and history was not rewritten.
- For check-api:
  - reject NaN and out-of-range ints at the request boundary
  - the store must save timezone-aware datetimes
  - wire `--slow-eval-warn` into `serve`
  - consider caching converted history per call record (performance)
  - the per-request JSON access log is still owed from the scaffold branch
- Deferred minors:
  - unknown top-level keys in policy files are accepted
  - `tools: [' ']` and duplicate tool names are accepted
  - some loader tests assert only the file, not the reason
  - ints from 2^63 to 2^64-1 become uint in CEL
  - no tests pin timestamp edge cases (offsets, microseconds, pre-1970)
  - `perf_counter` is used instead of `perf_counter_ns`
  - the property test does not generate naive datetimes inside history
- Verified: `HYPOTHESIS_PROFILE=ci make lint typecheck test validate` gives ruff and mypy clean, 138 passed and 2 benchmarks skipped, and `ok: 5 policies, sha256:b983136c41f3`.

### 2026-11-29: Check API (`feat/check-api`)

- Built:
  - **Store contract and memory store:** `veto.state.base` (the Store contract, `run_state_from`, `json_equal`) and `veto.state.memory.MemoryStore` (a per-run lock, idempotency scoped per run, and the result-reporting rules)
  - **The API:** `veto.api`, all five endpoints from spec section 9:
    - every error in the spec format, never 422
    - strict body parsing and the 1 MiB limit
    - one JSON access-log line per request
  - **Serving:** `veto serve` with `--policies`, `--store` and `--slow-eval-warn` and their env vars; `veto.config.parse_duration_ms`
  - **Walkthrough:** `scripts/walkthrough.sh` (`make walkthrough`) and the README quickstart
- Ran in parallel: Lane A (memory store) and Lane B (HTTP API) as separate agents in their own worktrees, built against a store contract committed first. The serve wiring followed. Each lane had its own review, and the whole branch had a final review.
- **Security findings, all fixed:**
  - A lone UTF-16 surrogate segfaults the CEL C++ engine, so two identical requests could kill the server. Now refused at the API and in the adapter (D-016).
  - `1e400`, lone surrogates and nesting from 500 to 990 levels were stored and then made `GET /v1/runs` return 500 for good. Now refused at the boundary, along with NUL characters and duplicate JSON keys (D-017).
  - The memory store left an empty run behind when decide failed, and treated `true` as equal to `1` for idempotency.
- Performance: removed the deep copy of the whole run on every check, which made a check about 15 times faster at 1000 calls.
- **Known exposure:** one run with large args slows every run, because history conversion runs on the event loop. It's now logged, and the fix is planned as the first Part 7 item (D-019).
- Decisions: D-016 (surrogates), D-017 (hostile JSON), D-018 (the first agent_id wins), D-019 (per-run cost).
- Deferred minors:
  - two tracebacks logged per 500
  - latency_us includes the per-run lock wait
  - an empty idempotency_key is accepted
  - Content-Type is not checked
  - the access log has no run_id when validation fails
  - custom-policy CEL errors can echo arg values at INFO
  - `[::1]` is treated as non-loopback
  - long ids are echoed in 404 messages
  - `..%2F` gives a 307
  - `make walkthrough` gives no hint when no server is running
  - the store does not validate `status` itself
  - a replay after a report returns the updated status
  - runs are never evicted
- Verified: `HYPOTHESIS_PROFILE=ci make lint typecheck test validate` gives ruff and mypy clean, 315 passed, 2 benchmarks skipped. The walkthrough against a live server prints `ok: allow, 204, allow, block`.
- Your optional step: report the surrogate segfault upstream at github.com/cel-expr/cel-python (repro in `tests/engine/test_cel_native_crash.py`).

### 2026-11-29: Trace replay (`feat/trace-replay`)

- Built:
  - **The replay package**, `veto.replay`:
    - `traces.py`: strict JSONL loading with exact file:line errors
    - `runner.py`: replays through the real engine and MemoryStore, the same state-building as the server
    - `metrics.py`: the confusion matrix, precision, recall, false-block rate, exact accuracy, per-policy counts, and null on zero denominators
    - `report.py`: text and `--json` output
  - **`veto test`**, with `--min-precision` and `--min-recall`, and exit codes 0, 1 and 2
  - **`veto.jsonsafe`**: shared strict JSON checks, so the API and replay refuse the same input
- Traces:
  - 20 hand-written runs (43 calls) in `testdata/traces/handwritten/`, each label with a note
  - `testdata/fixtures/failing.jsonl`, which proves exit 1
  - CI runs `make replay`, which fails the build on any mismatch
- Ran in parallel: the runner, metrics and CLI as one agent in a worktree, while I wrote the labeled traces. Labels came from reading the policies, never from running Veto.
- First numbers (in `docs/EVAL_LOG.md`): 43 of 43 match, with precision and recall at 1.000. That's expected, since labels and policies come from the same reading. It proves the harness, not the policies.
- Review:
  - **Label audit:** a reviewer re-derived all 43 labels from the policy text before running the tool, and agreed with every one.
  - **Fixed:** hostile trace files crashed with a traceback and exit 1. Replay accepted input the server refuses. Zero trace lines passed the CI gate.
- **Policy gaps found**, recorded in `docs/EVAL_LOG.md` for the eval loop:
  - negative refunds are allowed
  - `to: "x@evil.com,y@example.com"` passes the email allowlist
  - `bcc` and `cc` are never checked
  - there is no cumulative refund cap
- Deferred minors:
  - `expect_policies` cannot tell a fail-closed error violation from a real one
  - the whole trace file is read into memory
  - mixing `at` with default times can make time go backwards
- Verified: `HYPOTHESIS_PROFILE=ci make lint typecheck test validate replay` gives 412 passed, 2 skipped, and 0 mismatches.

### 2026-11-29: Python SDK (`feat/python-sdk`)

- Built `veto-guard` in `sdk/python`. It is a separate distribution that depends only on httpx, and it is installed editable into the dev environment through `[tool.uv.sources]`.
  - `client.py`: `Veto`, `Run.check` and `Run.report`. A 4xx raises `VetoRequestError`. A 5xx, a transport error or a malformed answer raises `VetoUnavailable`. Connection errors are retried twice (0.05 s, then 0.1 s) with the same idempotency key.
  - `guard.py`: `@run.guard` and `@run.guard(tool=...)`.
    - Checks the call, then raises `VetoBlocked` or `ApprovalRequired` with readable reasons.
    - Reports `succeeded` or `failed`. A failed report only logs a warning.
    - `fail_mode` decides what happens when Veto is down.
    - `functools.wraps` and the `ParamSpec` types are kept.
    - Async and generator functions, and invalid tool names, are refused at decoration time.
  - `_json.py`: binds args to the signature and flattens `**kwargs`. It mirrors the server's strict JSON rules, so unsafe args raise `VetoRequestError` before any request, and unsafe results degrade to a clipped `{"value": str}`.
- `examples/support_agent.py`: one scripted run that is allowed, needs approval and gets blocked.
- Isolation:
  - A ruff banned-api rule blocks `veto` imports.
  - A subprocess test blocks `veto` imports and imports every module.
  - The built wheel runs its tests in a clean venv with no server: 81 passed, 5 integration skipped.
- CI now runs `make sdk-test` and `make sdk-build`.
- Ran inline, with no parallel lanes, because the tasks were strictly sequential. One opus reviewer checked the whole branch at the end.
- Review fixes:
  - Results the server refuses (NUL, ints above 2**64, nesting over 64, over 1 MiB) used to leave the call `allowed` forever, which would block later legitimate refunds.
  - Lone-surrogate args crashed with a bare `UnicodeEncodeError`.
  - A kwarg named like `*args` hid the positional values from the policy.
  - Generator functions were reported before they ran.
- Deferred minors:
  - methods send `self` as a string arg, which defeats `repeat-call-loop` across instances
  - `functools.partial` and callable instances need `tool=` (not yet documented)
  - the report adds up to `timeout` latency to each tool return
  - httpx has no lower bound
- Verified: `make lint typecheck test sdk-test` gives ruff and mypy (strict on `veto_guard`) clean, 523 passed and 2 skipped. `uv build sdk/python` produces the wheel and sdist.

### 2026-11-30: Postgres store (`feat/postgres-store`)

- Built:
  - **Local database:** `docker-compose.yml` runs Postgres 17 on 127.0.0.1:5432, with a `veto` database and a separate `veto_test` database. Targets: `make db-up`, `make db-down`, `make test-pg`.
  - **Migrations:** `veto/state/migrations/001_init.sql` (the spec's schema) and `migrate.py`, which applies each file once under an advisory lock and records it in `schema_migrations`.
  - **`PostgresStore`:** one transaction per check, with a row lock on the run (`FOR UPDATE`) plus an in-process lock per run (D-022), and timestamps from the clock. The pool checks each connection before handing it out, so the store reconnects after a database restart.
  - **`Store.open()`:** called by the app lifespan.
  - **CLI:** `--store postgres` with `--database-url`. Startup connects once and migrates first. An unreachable database exits 1, a malformed URL exits 2, and the password is never printed.
  - **Replay:** `replay()` takes a store factory.
  - **CI:** a Postgres service container and `VETO_TEST_DATABASE_URL`.
- Ran in parallel: the store contract suite, as one agent in a worktree, while I built Compose and the migrations. Everything else was sequential.
- Proven:
  - The contract suite passes on both stores.
  - Two pools on one run keep `seq` at 1..50. Removing `FOR UPDATE` fails both concurrency tests.
  - Every labeled trace decides the same on both stores.
  - A run survives a server restart.
  - Dropped connections recover.
  - With the database gone, checks return a clean 500 and health returns 503.
- Review (opus, against the live database, with probes across 3 OS processes and a killed TCP proxy):
  - **Fixed:** idempotent retries with floats like 1e23 got 409 on Postgres only.
  - **Fixed:** checks queued on one locked run starved the pool for every other run.
  - **Fixed:** a malformed `--database-url` printed the password.
- Deferred minors:
  - the outage test fakes the outage with `close()`, not a real network drop (the reviewer's proxy probe showed recovery works)
  - if `open()` fails after preflight, uvicorn logs a traceback
  - `seq` and `latency_us` are int4
  - jsonb number changes are in D-023
- Verified: `make lint typecheck` is clean. `make test-pg` gives 578 passed and 2 skipped. Without a database, 537 passed and 43 skipped.

### 2026-11-30: Eval loop (`feat/eval-loop`)

- Built:
  - **`sim/generate.py`:** seeded and byte-identical across machines. It produces benign runs, the six spec faults, three gap probes (negative refunds, multi-recipient `to`, outside `bcc`) and the four boundary runs. Labels come from fixed rules, never from running Veto.
  - **`make sim`** commits `testdata/traces/generated/seed7.jsonl` (442 calls).
  - **`sim/demo_agent.py`:** an OpenAI-compatible LLM agent over httpx, with guarded fake tools and a ticket that carries a prompt injection.
    - `--record` and `--replay` cassettes use a request-hash drift check.
    - `sim/cassette_to_traces.py` drafts LABEL_ME traces.
    - `make demo-agent` replays the committed scripted cassette.
- Ran in parallel: the demo agent as one agent in a worktree, while I built the generator.
- **The eval loop**, decided by you (details in `docs/EVAL_LOG.md`):
  - Before: 23 misses out of 485, recall 0.750.
  - Fixes:
    - the new `refund-amount-positive` policy
    - an email allowlist that requires exactly one `@example.com` address in `to`, `cc` and `bcc`
    - subdomains kept blocked
  - After: 0 mismatches, recall 1.000, precision 1.000 in both runs. Policies are now 6, `sha256:0d2415bf0382`.
- Review (opus):
  - It independently reproduced the before and after numbers, audited every generated label, and checked determinism under four hash seeds.
  - **Fixed:** a failed `--record` wiped the existing cassette.
  - **Added:** a test pinning refund ranges per fault kind.
  - The policy findings (`%` routing, `reply_to`, unbounded local part, NUL in the CEL binding) are logged in EVAL_LOG for the next iteration.
- Deferred minors:
  - `make demo-agent` fails if `LLM_MODEL` is exported
  - the converter note omits the call status
  - the agent prints a run id even when Veto is down
- Verified: `make lint typecheck` is clean. 584 passed, 43 skipped (Postgres tests skip without the DB). `make sim` reproduces seed7 exactly. `make replay` gives 485 calls and 0 mismatches.
- Your optional step: record a real cassette with Ollama:
  - `brew install ollama && ollama pull qwen2.5:7b`
  - `make run`
  - `LLM_BASE_URL=http://localhost:11434/v1 LLM_MODEL=qwen2.5:7b uv run python sim/demo_agent.py --record sim/cassettes/ollama.jsonl`

### 2026-11-30: Benchmarks and packaging (`perf/benchmarks-packaging`)

- **Engine benchmarks:** `tests/bench` covers history 0, 10, 100 and 1000 against 1, 5 and 20 applicable policies, and asserts the decisions and how many policies applied. Profiling showed the conversion of history into CEL values was over 80% of a long run's check (D-019).
- **The fix:** `cel.py` now does exact-type dispatch, passes plain JSON through without copying, and caches timestamps. Checks are 1.8x to 2.1x faster on runs with history (10.0 ms to 4.7 ms at 1000 entries), and the slowest case is 10.8 ms. A Hypothesis equivalence test pins the output to the old conversion, and replay still gives 0 mismatches.
- **Load test:** `loadtest/check.js` and `run.sh` (k6, native or Docker). A run fails if any request or check fails.
- **Measured, with k6 in Docker on the same laptop, so these are lower bounds:**

  | Store | Comfortable at | Degrades at |
  |---|---|---|
  | Memory | 1,500 req/s (p99 4.4 ms) | between 1,500 and 3,000 |
  | Postgres | 750 req/s (p99 4.5 ms) | 1,500 (p99 152 ms) |

  No run had a failed request.
- **Docker:** a multi-stage, non-root image of 337 MB, with policies baked in and clean SIGTERM handling. Covered by `tests/test_docker.py`.
- **Docs:**
  - `docs/BENCHMARKS.md`: every number has its command, commit and machine
  - a user-facing `README.md`, verified by following it in a fresh clone
  - the spec moved to `docs/BUILD_SPEC.md`
  - the release checklist above
- **Ran in parallel:** k6 and Docker as one agent in a worktree, while I built and profiled the benchmarks.
- **Mistakes I made and caught:**
  - Two copies of the load script ran at once, doubling the load. I discarded those numbers and re-ran with a lock and a port check.
  - The spec rename landed inside the benchmarks commit.
- **Review (opus):**
  - It reproduced the medians within 3% and found no decision change from the fast path.
  - **Fixed:** `run.sh` exited 0 when every request failed.
  - **Corrected in the docs:** the warm-cache caveat (expect about 1.6x on a busy server), the fast path's in-process depth behavior, and the overstated wording about what the equivalence test covers.
- **Deferred minors:**
  - a deep hostile in-process value is re-scanned at each level
  - `python:3.12-slim` is not pinned to a digest
  - the healthcheck uses IPv4 only
  - k6's `textSummary` is fetched from jslib.k6.io at runtime
  - run.sh does not rewrite `[::1]`
- **Verified:** `make lint typecheck` is clean. `make test-pg` gives 630 passed. `make replay` gives 0 mismatches. The quickstart works from a fresh clone.

### 2026-12-03: MCP end-to-end (`test/mcp-e2e`)

- Built:
  - **`mcp_demo/server.py`:** three tools guarded by Veto, over stdio. One session is one run. It builds on mcp 2.x, where `FastMCP` is now `MCPServer` (D-024).
  - **`mcp_demo/client_test.py`:** the official client makes real `tools/call` requests: the happy path, the six faults, a failed lookup, odd and unknown arguments, separate sessions, and Veto going down. Side effects are read from a ledger file outside the server process.
  - **`mcp_demo/agent.py`:** the Part 6 agent with its tools discovered through `tools/list`, plus record and replay. `make mcp-agent` replays a scripted model.
  - **Traces:** `testdata/traces/handwritten/mcp_agent.jsonl`, 3 calls from an MCP run. `make replay` now covers 488 calls.
  - **Docs:** `mcp_demo/README.md` with a desktop client config.
- Ran in parallel: the agent, in a worktree, while I wrote the docs. I built the server and the client tests first, because the agent depends on them.
- Found while building: the MCP SDK hides the text of unknown exceptions, so a plain `@run.guard` blocks the call but never tells the model why. It also silently drops arguments a tool doesn't have.
- Review (opus, about 60 argument shapes, racing calls and disconnects over raw stdio): no side effect got past the guard.
  - **Fixed:** the agent treated an outage as an ordinary error when checks failed but reads worked. The server now states the outcome in `_meta`.
  - **Fixed:** a lone surrogate in a model's argument crashed the agent.
  - **Added:** a test that stdout carries only the protocol.
- Deferred minors:
  - `--record` into a missing directory gives a traceback
  - Ctrl-C prints a traceback in the agent, and the server started by hand ignores it until stdin closes
  - the tests fail if `HTTP_PROXY` is set without `NO_PROXY`
- Not run here: the Postgres tests, because Docker was not running. No code under `src/` changed. CI runs them.
- Not tested: a real desktop client, and recording with a real model. Both are your optional steps.

### 2026-12-04: Product page (`feat/demo-ui`)

- **Scope, your call:** a product page with instructions on a public link. The spec's live mode was dropped (D-025).
- Built:
  - **`ui/`:** an Astro site with a home page, a setup page and a 404. Concept and design rules are in `ui/DESIGN.md`: the page is split between the agent's side and the real world, and Veto is the line.
  - **The demo:** a visitor makes calls as the agent. All 729 possible states were computed by the real engine (`ui/scripts/build_data.py`, `make ui-data`).
  - **Publishing:** `.github/workflows/site.yml` builds and tests on pull requests, and publishes to GitHub Pages from `main` only.
- Kept honest by tests:
  - `tests/test_ui_data.py`: the committed data is current, and 300 random click sequences match the engine
  - `tests/test_ui_snippets.py`: the setup page's sample rule, trace and Python example are cut out of the page and run, and the output shown is what it prints
  - `ui/tests/site.test.mjs`: 9 browser tests over the built site, including widths from 360 to 1920 px, keyboard, no JavaScript, and no third-party requests
- Wrong claims I had written and then removed while checking the page against the code:
  - that Veto holds a call until a person approves it (nothing resumes a call)
  - that the same call in the same run always gets the same answer (history changes it)
  - that every change must pass the trace set (CI runs it, but nothing blocks a merge)
- Review: two fresh critics, given only screenshots and reports, scored it 7.5 and then 7.8 out of 10 on the skill's Awwwards-style rubric. Most of their fixes are in. The last round was not scored again.
- Measured by the skill's tool on a throttled phone: main content in about 0.5 s, 0 accessibility violations from axe, no console errors. About 135 KB for the heaviest page by its estimate, which does not count the script (about 33 KB compressed).
- Not done:
  - the critics' idea of acting out the feature list at the line
  - a 30-second screen recording, which is yours
  - the page has not run on GitHub Pages yet, only locally under the same `/Veto/` path (later moved to Cloudflare at the root, see 2026-12-06)

### 2026-12-05: Calmer look for the product page (`feat/demo-ui`)

- Your call: keep the animations, the demo and the setup guide, but drop the loud pink and green and the oversized type.
- Colors: two quiet neutral halves (warm off-white, cool grey) and a softer red line. Text is dark on both sides, and code blocks stay dark. The palette is recorded in `ui/DESIGN.md`.
- Type: headings, call lanes, the proof numbers and the closing word are all smaller and lighter.
- The share image (`ui/public/og.png`) and the favicon were redrawn to match.
- Checked: 9 of 9 browser tests, 11 of 11 page-data and snippet tests, 0 accessibility violations from axe on the home and setup pages, no sideways overflow. No outside critic scored this version.

### 2026-12-05: Product page rebuilt: color, layout, less text (`feat/demo-ui`)

- Your calls, in order: calmer than pink and green; then "no color at all" with greys; then change the layout altogether, cut the text, and let animation explain.
- Colors: periwinkle (agent's side), ultramarine (real world), an orange line. Recorded in `ui/DESIGN.md`.
- Home page layout:
  - the hero puts the headline over a strip where calls hit the line
  - a new looping How it works scene plays the engine's own answers
  - features are a few words each
  - the proof counts 23 down to 0
- The setup page, the demo's answers and the page wipe are unchanged.
- Fixed while checking: on a throttled phone the page moved as it loaded (CLS 0.12). It is now 0.
- Checked: 9 of 9 browser tests, 0 accessibility violations on the home and setup pages, no sideways overflow, no console errors. No outside critic scored this version.


### 2026-12-05: A real product page (`feat/demo-ui`)

- Your call: keep the words, rebuild the page from scratch like a product page, with supermemory.ai as loose inspiration.
- Layout:
  - a hero with a live run of five calls
  - a facts strip
  - How it works
  - the demo
  - six feature cards
  - rules
  - proof
  - a closing section
  - the setup page and 404 follow the same layout
- White page, navy text, the orange line as the one color. Headings are set in Newsreader.
- Zodiak was dropped before it was committed: its license forbids putting the font files in a public repo. Newsreader is open license.
- Rows show only the key argument, so no call is cut off at any width. A new browser test checks this. It was confirmed to fail on the old layout.
- Checked:
  - 10 of 10 browser tests and 11 of 11 Python page tests pass
  - 0 type errors and 0 axe violations
  - phone CLS 0.001, LCP about 0.9 s
  - no overflow
- Share image redrawn from the finished run.
- Jury (an independent critic that saw only screenshots): 7.1 from the critic, about 8.2 as a jury estimate, in the Site of the Day range. Card: `ui/.jury/127.0.0.1-4400/scorecard.md` (not committed).
- Fixed from its list:
  - a phone menu
  - the setup page opens on its title on phones
  - the current page is marked in the header
  - the logo's focus box and hover
  - the proof count no longer shows a number in between
- Left for later: carry the line into the feature cards and proof; subset the fonts.

### 2026-12-06: Dark theme, and hosting on Cloudflare (`feat/demo-ui`)

- Dark theme: it follows the system until you pick one with the switch in the header, and the choice is kept across pages. Every color is defined once for both themes (`light-dark()`). New browser tests cover the switch and run axe's contrast check on every page in both themes.
- Hosting moved from GitHub Pages to Cloudflare, at your request: https://veto.ritvikreddy.dev.
  - `ui/wrangler.jsonc` serves the built files from the root with the site's 404 page, only at that domain.
  - The workflow still builds and tests every pull request. On main it deploys exactly the tested files with `wrangler-action`.
  - The base path `/Veto/` is gone; links, the sitemap, robots.txt and the share image now point at the new domain.
  - `wrangler deploy --dry-run` reads the config and the 18 built files without errors. The real deploy needs your token, so it has not run.
- Checked: 13 of 13 browser tests, 7 of 7 workflow tests, 0 type errors.

### 2026-12-10: Veto explains itself to the model, and `make chat` (`feat/chat-demo`)

- Why: in a live test with qwen2.5:7b, the model told the user "I have sent the order details" after Veto blocked the email, and once without calling the tool at all. A chatbot that uses Veto needs a plain account of what was stopped, so it can answer its user honestly.
- SDK (`veto-guard` 0.2.0): `VetoBlocked` and `ApprovalRequired` carry the tool name and a new `for_model()`. It says which call was stopped, that it did not run, Veto's reason, and to tell the user rather than claim it happened. `str(exc)` is unchanged, so 0.1.0 code keeps working.
- MCP server: the refusal text is now `for_model()`. The call id and policy ids moved to `_meta` (`veto-guard/call_id`, `veto-guard/policies`). The agent cassette was regenerated for the new text.
- `make chat` (`sim/chat.py`): type to a model over the demo shop. After each reply it prints Veto's decision for every call, and a `veto>` line for each block or hold, taken from Veto's record and not from the model.
- Checked: 647 tests, 114 SDK tests, 32 MCP tests, the demo replay, lint and mypy all pass. Live run on qwen2.5:7b: the model told the user the 250 refund needs approval and the outside email was blocked, with no false claims.
- Publishing: merging to main now publishes a new SDK version, at your request. `publish-sdk.yml` runs on pushes to main that touch `sdk/python/`. It asks PyPI whether the version exists (200 skips, 404 publishes, anything else fails), then tests, builds, waits for your approval in the `pypi` environment, publishes, and tags the commit `veto-guard-v<version>`. The tag trigger is gone. The PyPI trusted publisher needs no change: the workflow file and environment names are the same.
- Your step: after merging this branch, approve the publish-sdk run in the Actions tab. That publishes 0.2.0.


### 2026-12-10: Roadmap for learning rules from admin feedback (`docs/learning-roadmap`)

- Planned the ideas in `future_plans.md` as 8 features, one branch each, in `docs/superpowers/plans/2026-12-10-learning-policies-roadmap.md`: approvals that resolve, a rule assistant, admin intent and feedback, versioned rules, trusted facts, shadow testing, rule suggestions, bounded auto-activation.
- Changed from `future_plans.md`, at your request or for safety:
  - added the rule assistant (plain-English drafts, rule health checks, fixes for test misses), so writing CEL is less work
  - moved versioned rules ahead of suggestions, so accepting one has a safe on and off switch
  - made trusted facts a feature of its own, so "verified" can't come from the agent
- Rule added: every branch and session appends here.
- Also this session (merged before this branch): `for_model()` in the SDK, `make chat`, publish-on-merge for the SDK, and a shorter README. Commits no longer carry a Claude co-author line (set in `~/.claude/settings.json`).
- Next step: the detailed plan for `feat/approvals`.

### 2026-12-12: Plan for `feat/approvals`

- Branched `feat/approvals` off main (66d3a5f). Wrote the detailed TDD plan: `docs/superpowers/plans/2026-12-12-approvals.md` (8 tasks: migration, stores, admin auth, endpoints, SDK resume, webhook, CLI, demo and docs).
- Decisions proposed in the plan, waiting for your OK: one shared admin token with a self-declared reviewer (D-027), a token-free agent status route `GET /v1/calls/{id}` (D-028), an approved call keeps its original `decision` and only its `status` changes (D-029).
- No code written yet. Plan is uncommitted until you approve it.
- Seen on the way: `CLAUDE.md` is listed in this file but does not exist in the repo, and `future_plans.md` is still untracked (the roadmap links to it).

### 2026-12-12: Approvals that resolve (`feat/approvals`)

- Built, in plan order (`docs/superpowers/plans/2026-12-12-approvals.md`):
  - migration 002: `approved` and `denied` statuses, `reviewer`, `review_reason`, `reviewed_at`, and a partial index on held calls
  - `Store.decide_approval`, `list_pending`, `get_call` in the memory and Postgres stores, with one contract suite on both; shared rules in `check_pending` and `check_reportable`
  - `VETO_ADMIN_TOKEN` bearer auth: 503 if unset, 401 if wrong, constant-time compare
  - `GET /v1/approvals`, `POST /v1/calls/{id}/approve|deny`, and a token-free `GET /v1/calls/{id}` status route for agents
  - SDK 0.3.0: `Run.wait_for_approval`, `@run.guard(wait_for_approval=, on_pending=)`, and a "still waiting for a person" `for_model()` after a timeout
  - `VETO_APPROVAL_WEBHOOK` (and `VETO_PUBLIC_URL`), sent after the check answers and never able to fail it
  - `veto approvals list|approve|deny`, `make chat` waiting (`CHAT_APPROVAL_WAIT`, default 120 s)
  - decisions D-027 (shared admin token, reviewer not verified), D-028 (agent status route is open), D-029 (approval is per call, original verdict kept)
- Checked (all run in this session):
  - `make lint typecheck test sdk-test` after every commit, last run 819 passed and 14 skipped, 135 SDK tests passed, with Postgres. Docker was off, so a throwaway Postgres 18 ran on port 54329 and `VETO_TEST_DATABASE_URL` pointed at it. Without it the Postgres cases skip.
  - `make validate replay`: 488 traces, 0 mismatches.
  - A real run, `veto serve` plus the SDK plus the CLI in separate processes, with no model:
    - an approved refund ran and returned `{'refund_id': 'R1', 'amount': 250.0}`
    - a denied refund raised `VetoBlocked` with "A reviewer denied this call: not damaged"
    - after one 250 refund was approved, an identical second one was still `pending_approval`
  - The "done when" line with a real chatbot (`make chat` on a model) is not run: it needs your model. The chat tests cover it with a scripted model against a real server.
- Differences from the plan: `VETO_ADMIN_TOKEN` was wired into `veto serve` in the webhook commit, and `httpx` became a runtime dependency in its own commit. The plan's index was an addition after review.
- Not done, by design: scope or intent on a decision (feature 3), per-admin identity.
- Your steps: push `feat/approvals`, open the PR and merge it. After the merge, approve the `publish-sdk` run in the Actions tab to publish veto-guard 0.3.0. To try it: `export VETO_ADMIN_TOKEN=...; make run`, then `LLM_BASE_URL=http://localhost:11434/v1 make chat`, and in a third terminal `uv run veto approvals approve <id>`.


### 2026-12-12: Plan for `feat/rule-assistant`

- `feat/approvals` is merged (PR #14). Branched `feat/rule-assistant` off main (f364a70). Wrote `docs/superpowers/plans/2026-12-12-rule-assistant.md`: 12 tasks (dump rules, the gate, doctor findings and fix, stored calls, `rules doctor`, suggest, `test --suggest`, templates and `draft`, safe writer, optional LLM, docs).
- Decisions proposed, waiting for your OK (D-030 to D-033 in the plan): doctor reads traces and optionally the database; only erroring rules get a fix, and only a behavior-preserving guard; suggest is a bounded clause search that never weakens a block rule; draft has three templates and takes values the sentence lacks with `--set`.
- Cut from the roadmap on purpose: the LLM may pick a template and fill its fields, but does not write free-form CEL (its test cases would be labeled by the model itself).
- No code written yet. The plan and this entry are uncommitted until you approve.

### 2026-12-12: Rule assistant (`feat/rule-assistant`)

- Built, in plan order (`docs/superpowers/plans/2026-12-12-rule-assistant.md`):
  - `policy_to_yaml`, `dump_policies`, `build_policy_set` (rules from a list, version = hash of the dumped text)
  - `veto.assist.gate`: compile the candidate, replay every labeled trace, list each decision that differs from the baseline. Every suggestion and draft passes it before anyone sees it.
  - `veto rules doctor` (`--policies --traces --database-url --json`): never matched, errors at runtime (with a behavior-preserving `!has(call.args.X) || (...)` fix), overruled, always approved (needs the database), and "no traffic" for rules whose tools never appear. `Store.list_calls` on both stores, one contract suite.
  - `veto test --suggest`: bounded clause search over one rule per miss group, never loosens a `block` rule.
  - `veto rules draft "<sentence>" [--set k=v] [--template] [--write-rule FILE] [--write-cases FILE] [--llm]`: three templates with generated labeled cases, `--set` for values the sentence lacks, a safe writer (text append, temp file and `os.replace`, refuses a duplicate id, a file that does not end in `policies:` or a result that does not load), and an optional model that only picks a template and fills field values.
  - decisions D-030 to D-033; README section "Rules that help you write rules" with real output.
- Checked (all run in this session):
  - `make lint typecheck test sdk-test validate replay`, last run 995 passed and 14 skipped, 135 SDK tests passed, with a throwaway Postgres 18 on port 54329 (without `VETO_TEST_DATABASE_URL` the Postgres cases skip: 74 skipped). `make replay`: 488 steps, 0 mismatches.
  - The three "done when" lines, run for real and pinned in `tests/assist/test_done_when.py`:
    - `doctor` on `testdata/fixtures/doctor/planted.yaml`: 3 findings in 3 rules over 488 calls (refund-over-9000 never matched, email-subject-length errors in 3 of 132 calls, refund-over-500 overruled) and "no traffic" for delete-account-needs-approval
    - `test --suggest` on `testdata/fixtures/pre_gap_fix` (23 mismatches): `refund-amount-cap` widened with `has(call.args.amount) && call.args.amount <= 0`, fixes 9 of 9, breaks nothing; the whole command took 1.5 s, the search about 1.3 s
    - `draft "only email addresses at our domain" --set domain=example.com`: `gate: own cases 13/13 pass, existing traces 488 steps, 0 decisions change`; its decisions on its 13 cases equal the starter email rule's
  - Writing into a copy of `policies/starter.yaml` kept every original byte, the copy validated and `veto test` still had 0 mismatches.
- Self-review of the whole branch found two real defects, both fixed with a test that failed first: a limit written in non-ASCII digits (`٥`) passed validation, and `--write-rule` on a symlinked policy file would have replaced the link with a regular file. No subagent reviewer was used (none was asked for), so this is a review by the author.
- Limits you should know: the email suggestion (`has(call.args.bcc)`, fixes 8 of 14) fits the traces more than the intent, and the output says to check it; stored calls replay with every allowed call as succeeded (D-030); no model was called for real, the `--llm` path is tested against a mocked endpoint only.
- Not done, by design: the model does not write free-form CEL (D-033); the doctor does not fix dead, overruled or always-approved rules (D-031).
- Your steps: push `feat/rule-assistant`, open the PR and merge it. To try it: `uv run veto rules doctor --policies testdata/fixtures/doctor/planted.yaml`, then `uv run veto test --policies testdata/fixtures/pre_gap_fix --suggest`, then `uv run veto rules draft "only email addresses at our domain" --set domain=example.com`. For `--llm`, set the three `VETO_ASSIST_LLM_*` variables to your own endpoint.

### 2026-12-12: Plan for `feat/approval-feedback`

- `feat/rule-assistant` is merged (PR #15). Branched `feat/approval-feedback` off main (e18d172), the roadmap's name for feature 3. Wrote `docs/superpowers/plans/2026-12-12-approval-feedback.md`: 5 tasks (feedback module, stores and migration 003, API intent and `GET /v1/feedback`, CLI, docs and end-to-end check).
- Decisions proposed, waiting for your OK (D-034 to D-036 in the plan): `scope` is mandatory and `category` needs conditions the call itself meets; feedback is its own table written in the same transaction as the decision, with redacted args; redaction by dotted paths in `VETO_FEEDBACK_REDACT`, retention by a `veto feedback purge` command you run from cron.
- Breaking on purpose: approve and deny need `scope` (and `--scope` on the CLI). The SDK does not call them, so nothing to publish.
- No code written yet. The plan and this entry are uncommitted until you approve.

### 2026-12-12: Admin intent and feedback (`feat/approval-feedback`)

- Built, in plan order (`docs/superpowers/plans/2026-12-12-approval-feedback.md`):
  - `veto.feedback`: `Scope`, `Conditions` (`arg_max`, `arg_equals`, `agent_id`), `parse_conditions`, `conditions_hold`, `redact_args`, `parse_redact_paths`, `FeedbackEntry`, `FeedbackRecord`
  - migration 003 (`feedback` table, no foreign key to `calls`); `Store.decide_approval(..., feedback)`, `list_feedback`, `purge_feedback` in both stores, one contract suite on both, and the status change and the row written together
  - approve and deny need `scope`; `category` must carry conditions the call itself meets; `GET /v1/feedback`; `VETO_FEEDBACK_REDACT` wired into `veto serve`
  - `veto approvals approve|deny --scope [--max --equals --agent]`, `veto feedback list|purge`
  - decisions D-034 (intent is mandatory), D-035 (own table, written with the decision), D-036 (redaction by path, retention by a command)
- Checked (all run in this session):
  - `make lint typecheck test sdk-test` after every commit, last run 1110 passed and 14 skipped, 135 SDK tests passed, with a throwaway Postgres 18 on port 54329. `make validate replay`: 488 steps, 0 mismatches.
  - A real run, `veto serve --store postgres` with `VETO_FEEDBACK_REDACT=card.number`, driven by curl and the CLI:
    - approve without `scope`: `400 invalid_request: scope: Field required`
    - `--scope category --max amount=100` on a 250 refund: `400 invalid_intent: ... the call's amount (250) is above the ceiling 100`, call still held
    - `--scope category --max amount=500 --agent support-bot`: approved, and `veto feedback list` showed the row
    - the raw row from `row_to_json` held `{"card": {"last4": "1111"}, ...}`; a search of the table for the card number found 0 rows
    - `veto feedback purge --older-than-days 30` purged 0, then 1 after the row was aged 40 days, and both calls were still there
- Differences from the plan: `FeedbackRecord` holds `(feedback_id, created_at, entry)` rather than repeating the entry's fields. This API never answers 422, so intent problems are `400 invalid_intent` (a missing or unknown scope is `400 invalid_request`).
- Limits you should know: the approve response and the `calls` table still hold the call's real arguments (the engine needs them); only the feedback copy is redacted. The `reason` text is not scanned. Redaction matches keys exactly (case-sensitive). The reviewer name is still as typed (D-027).
- Breaking on purpose: approving or denying without `--scope` is refused. The SDK does not call those endpoints, so veto-guard is unchanged and there is nothing to publish.
- Not done, by design: turning feedback into rule suggestions (feature 7); per-admin identity.
- Your steps: push `feat/approval-feedback`, open the PR and merge it. Set `VETO_FEEDBACK_REDACT` to the argument paths that are sensitive in your tools, and run `veto feedback purge --older-than-days N` from cron if you want retention.

### 2026-12-13: Plan for `feat/policy-versions`

- `feat/approval-feedback` is merged (PR #16). Branched `feat/policy-versions` off main (a3620b0). Wrote `docs/superpowers/plans/2026-12-13-policy-versions.md`: 5 tasks (locked rules, text parsing and diff; stores and migration 004; the live runtime and API; `veto policies`; docs and end-to-end check).
- Decisions proposed, waiting for your OK (D-037 to D-040 in the plan): a version id is the loader's hash and the stored content is canonical YAML; once the store has an active version it beats the files on restart (so a rollback is never silently undone); publish and rollback are optimistic (a stale parent is 409) with the CLI defaulting the parent to the active version; other servers follow by polling every 3 s instead of LISTEN/NOTIFY; empty rule sets are refused; `locked: true` is enforced for a learner publish path that no learner uses yet.
- No code written yet. The plan and this entry are uncommitted until you approve.

### 2026-12-13: Versioned rules (`feat/policy-versions`)

- Built, in plan order (`docs/superpowers/plans/2026-12-13-policy-versions.md`):
  - `Policy.locked`, `parse_policies(text)`, round-trip through `dump_policies`, `diff_policies` and `locked_changes`
  - migration 004 (`policy_versions`, `policy_activations`) and `publish_policy`, `activate_policy`, `get_active_policy`, `get_policy_version`, `list_policy_versions`, `list_activations` in both stores, one contract suite on both, compare-and-switch under one lock (an advisory lock in Postgres)
  - `PolicyRuntime`: compile first, store, then swap one reference; seed on start; follow the store by polling; a stored version that does not compile is skipped, never served
  - `POST /v1/policies`, `GET /v1/policies/versions`, `GET /v1/policies/{version}`, `POST /v1/policies/{version}/activate` (admin); `GET /v1/policies` now shows `locked`
  - `veto policies list|diff|publish|rollback`, `VETO_POLICY_POLL` (default `3s`, `0` off)
  - decisions D-037 to D-040
- Checked (all run in this session):
  - `make lint typecheck test sdk-test` after every commit, last run 1211 passed and 14 skipped, 135 SDK tests passed, with a throwaway Postgres 18 on port 54329. `make validate replay`: 488 steps, 0 mismatches.
  - A real run, two `veto serve` processes on one Postgres with `VETO_POLICY_POLL=1s`, driven by the CLI and curl:
    - both allowed `delete_account` under the seed version `sha256:0d2415bf0382`
    - a publish through :18101 (`veto policies publish`, a locked blocking rule, version `sha256:e76243425d98`): after 2.5 s both servers blocked it and reported the new version
    - `veto policies diff` showed the six starter rules removed and `no-delete` added
    - a rollback through :18102: after 2.5 s both servers allowed it again under `sha256:0d2415bf0382`
    - roll forward, then restart :18102 with the old files on disk: it served `sha256:e76243425d98` and logged "the rules on disk differ from the active stored version"
    - the stored calls were untouched (7 rows)
  - The first run of that script mis-parsed a version id from `list`; a second run with the id taken properly gave the output above. Its "stale parent" step used the already-active content, which is a no-op by design (D-039), so the 409 is proven by tests (`test_a_stale_parent_is_409_and_changes_nothing`, two concurrent publishes, both stores), not by that run.
- Found and fixed on the way: `veto policies` and `veto feedback` printed errors with a `veto approvals:` prefix (a test failed first). A YAML fixture with `message: no` loaded as the boolean false (my fixture, not the loader).
- Differences from the plan: none beyond small ones recorded in the ledger. `GET /v1/policies` gained `locked`, and `Engine` gained a `slow_eval_warn_ms` property so a swap keeps the setting.
- Limits you should know: the CLI's default `--parent` is the version active now, so it gives no stale protection unless you pass `--parent` (D-039); servers can disagree for up to one poll interval after a publish; `author` is as typed (D-027); the `locked` guard is enforced for a learner path that does not exist yet; empty rule sets cannot be published.
- Breaking, on purpose: after the first start on a database, editing the files and restarting changes nothing; publish instead (D-038). The memory store still starts from the files every time.
- Not done, by design: shadow testing on versions (feature 6), suggestions (feature 7), auto-activation (feature 8), version names or messages, LISTEN/NOTIFY.
- Your steps: push `feat/policy-versions`, open the PR and merge it. To try it: `make run` in one terminal, then `uv run veto policies list` with `VETO_ADMIN_TOKEN` set; on Postgres, start two servers and publish through one.


### 2026-12-14: Plan for `feat/trusted-context`

- `feat/policy-versions` is merged (PR #17, after fixing a CI-only failure: three Postgres tests truncated tables before the store had migrated an empty database; they now open the store first). Branched `feat/trusted-context` off main and wrote `docs/superpowers/plans/2026-12-14-trusted-context.md` (4 tasks). You approved it as written.

### 2026-12-14: Trusted facts (`feat/trusted-context`)

- Built, in plan order:
  - `Call.context` and a `context` CEL variable (ints keep their type; NaN, infinity and lone surrogates fail closed); replay traces take an optional `"context"`
  - migration 005 (`calls.context`, `feedback.context`), `CheckInput.context`, `CallRecord.context`, `FeedbackEntry.context` in both stores, `redact_context`
  - `POST /v1/check` accepts `context` only with `X-Veto-Context-Token` = `VETO_CONTEXT_TOKEN`, else `400 untrusted_context` before anything is stored; admins see the context on approvals and feedback; agent endpoints never do
  - `veto serve` reads `VETO_CONTEXT_TOKEN` and exits 2 if it equals the admin token
  - decisions D-041, D-042, README "Trusted facts"
- Checked (all run in this session):
  - `make lint typecheck test sdk-test` after every commit, last run 1255 passed, 14 skipped; 135 SDK tests passed; Postgres 18 on port 54329. State, replay and feedback tests also run against a freshly created empty database (297 passed).
  - A real run, `veto serve` on Postgres with both tokens and `VETO_FEEDBACK_REDACT=context.claim.ssn`, driven with curl:
    - the agent putting `verified: true` in its args: `require_approval`
    - `context` with no token and with a wrong token: `400 untrusted_context`, same message; run `b` did not exist afterwards (404) and the database had no rows for `b` or `b2`
    - the backend with `claim.verified: true`: `allow`; with `false`: `require_approval`
    - the admin approval list showed the context (including the ssn); after approving, the feedback copy was `{"claim": {"verified": false}}` (ssn removed); the `calls` table kept the real context
    - the server log held neither token
  - The first check of "the agent's run view has no context" printed 1 because the violation message says "the claim is not verified"; the context itself is not there (`test_context_is_not_on_the_agent_endpoints` asserts the ssn is absent from it).
- Found and fixed on the way: a test file named like another (`test_context.py`) broke collection; a CLI test using `capsys` left a log handler on a closed stream, so the token check now runs before logging is configured; the memory store's "no per-record deep copies" test allowed 4 copies and a new record now needs 5, so it allows 6 (still a fixed count, not one per stored record).
- Differences from the plan: none beyond those. `context: null` is `400` (the field has no `None` default).
- Limits you should know: one token for every backend, no rotation; whoever holds it can assert any fact; the stored call keeps the real context (only the feedback copy is redacted), so facts with secrets sit in the database; past calls' context is not in `history`; a path starting `context.` always means the context, never an argument named `context`; the SDK does not send context.
- Not done, by design: SDK support, types or schemas for facts, rotating tokens, shadow testing (feature 6), suggestions from feedback (feature 7).
- Your steps: push `feat/trusted-context`, open the PR and merge it. To try it: set `VETO_CONTEXT_TOKEN` and `VETO_ADMIN_TOKEN`, add a rule that reads `context.` and send checks from your backend with the header (README "Trusted facts").

### 2026-12-15: Plan for `feat/shadow-eval`

- `feat/trusted-context` is merged (PR #18). Branched `feat/shadow-eval` off main and wrote `docs/superpowers/plans/2026-12-15-shadow-eval.md` (5 tasks). You approved it as written.

### 2026-12-15: Shadow testing (`feat/shadow-eval`)

- Built, in plan order:
  - the candidate slot: migration 006 (`shadow_candidates`, `calls.shadow`), `set_shadow_candidate` and `get_shadow_candidate` in both stores, `POST /v1/shadow` (a version, or null to clear), `GET /v1/shadow`; servers follow it by polling; activating the candidate clears the slot
  - evaluation after the answer: a background task on the run state the active decision used, stored on the call with `record_shadow`; failures logged and dropped; idempotent retries skipped
  - the report: counting rules in `veto.state.shadow_report`, `Store.shadow_report`, `GET /v1/shadow` with the report, `veto shadow set|clear|report`
  - `veto test --feedback --counterexamples --baseline --url`: decisions as labeled cases, boundary cases labeled by the baseline rules
  - decisions D-043 to D-046, README "Shadow testing"
- Checked (all run in this session):
  - `make lint typecheck test sdk-test` after every commit, last run 1333 passed, 14 skipped; 135 SDK tests passed; Postgres 18 on port 54329. State tests also pass against a freshly created empty database (188 passed).
  - The done-when test (`tests/test_done_when_shadow.py`, both stores): a candidate holding refunds only above 500 against active above 100, traffic of 50, 100, 150, 400, 500, 600 and a lookup: 7 checks, exactly 3 disagreements (150, 400, 500, `require_approval -> allow`, `by_rule` `{refund-held: 3}`), every response identical to a run with no candidate, stored decisions unchanged. The plan said 150 and 400; 500 also differs because the rule is `> amount`, so the plan's arithmetic was off by one, not the code.
  - A real run, two `veto serve` processes on one Postgres with `VETO_POLICY_POLL=1s`: published a candidate (damaged items up to 300 allowed) and rolled back to the seed through server 1, set it as candidate through server 1; server 2 reported it after 2.5 s; six checks sent to server 2 (50, 150, 250 damaged, 250 other, 400 damaged, 600 other); the report asked of server 1 showed 6 checks, 2 disagreements (150 and 250 damaged, `require_approval -> allow`), the other four identical. Then I approved the 250 call with `--scope category --max amount=300 --equals category=damaged`: `veto test --feedback --counterexamples --baseline active/` on the scoped candidate passed (9 cases, 0 mismatches); the active rules failed the feedback case; a candidate that raised the threshold for everyone failed `cx-...-other-category-category`. No errors in either server log.
- Found and fixed on the way: truncating `policy_versions` now also needs `shadow_candidates` (foreign key), in every test; a circular import (the stores need the counting code, which needs the store types) fixed by putting the counting code in `veto.state.shadow_report`; my first counterexample "repeated" used the approved call itself, which a good candidate must change, so it now repeats the just-over-limit call; a CLI test asserted a message prefix that an earlier test's log handler can precede.
- Differences from the plan: the done-when numbers above; the counting code lives in `veto/state/shadow_report.py` (re-exported from `veto.shadow`); run ids of counterexamples carry the variant name.
- Limits you should know: one candidate at a time; shadow evaluation costs another evaluation and a write per check on the same event loop, with no sampling; the report reads at most the newest 5000 disagreements (`truncated` says so); `veto test --feedback` reads at most 500 decisions and uses redacted args; failed or wrong-order lookups are not generated; a candidate is compared by decision, so a change in which rule fires with the same decision is not a disagreement; an idempotent retry is not shadowed again.
- Not done, by design: suggestions (feature 7), auto-promotion (feature 8), several candidates, sampling, a worker thread for shadow evaluation.
- Your steps: push `feat/shadow-eval`, open the PR and merge it. To try it: publish a version, roll back to the old one, `veto shadow set <new>`, send traffic, `veto shadow report`; and `veto test --feedback --counterexamples --baseline policies/ --policies <candidate dir>` with `VETO_ADMIN_TOKEN` set.

### 2026-12-16: Plan for `feat/rule-suggestions`

- `feat/shadow-eval` is merged (PR #19). Branched `feat/rule-suggestions` off main and wrote `docs/superpowers/plans/2026-12-16-rule-suggestions.md` (7 tasks). You approved it with "ok".

### 2026-12-16: Rule suggestions (`feat/rule-suggestions`)

- Built, in plan order:
  - `veto.learn`: scopes with a checked clause builder and a Python mirror (`scope.py`), grouping and the two templates, narrow and hold (`propose.py`), the gates (`gates.py`), the optional model reading (`reasons.py`)
  - migration 007 (`suggestions`), `Suggestion` and its methods in both stores, `put_policy_version`, `ShadowReport.unexpected` and `Store.shadow_report(..., expected=)`
  - `POST/GET /v1/suggestions`, `GET /v1/suggestions/{id}` (with `stale` and the shadow state), `POST .../reject`, `.../shadow`, `.../accept`; `VETO_SUGGEST_MIN_SHADOW` (default 20)
  - `veto suggestions generate|list|show|shadow|accept|reject`, `generate --llm`
  - decisions D-047 to D-050, README "Rule suggestions"
- Checked (all run in this session):
  - `make lint typecheck test sdk-test` after every commit, last run 1487 passed, 14 skipped; 135 SDK tests passed; `make validate replay` clean (exact_accuracy 1.000). Postgres 18 on port 54329; the migration tests re-create the schema on an empty database.
  - The done-when test (`tests/test_done_when_suggestions.py`, both stores): three approvals (150, 200, 250 damaged, verified claim, `category`, `arg_max amount=250`) give one narrow suggestion on `refund-large-needs-approval` with all six gates passed; accept before shadowing is `409 shadow_not_clean`; after 20+ checks it succeeds and is active; a verified damaged 250 is allowed, and 251, 0, -1, 501, another category, no claim, an unverified claim and 251 twice decide exactly as before.
  - A real run, `veto serve` on Postgres with both tokens, driven with the CLI and a small script: three held refunds approved with `--scope category --max amount=250 --equals category=damaged`; `generate` proposed one suggestion (488 traces, 3 feedback cases, 24 counterexamples, all passed); a second `generate` said `already suggested`; `accept` before shadowing was refused (`0 checks, at least 20 needed`, exit 1); after `shadow` and 12 in-scope or out-of-scope refunds plus 3 boundary runs the report showed 31 checks, 8 disagreements (all `require_approval -> allow`, the 8 in-scope ones), 0 unexpected; `accept` published `sha256:8a09ea04138f` (the seed `sha256:0d2415bf0382` kept); afterwards 250 verified damaged was `allow`, and 251 (twice), another category, no claim and an unverified claim were `require_approval`, 0, -1 and 501 were `block`; a second accept was `409 conflict`. The server log held no traceback and neither token.
  - `veto test --feedback --counterexamples --baseline <old rules>` against the new rules: 515 cases, 3 mismatches, all the three feedback cases, which the lookup rule blocks because a stored decision is replayed without its earlier lookup (same 3 with the old rules, plus `refund-large-needs-approval` in their list); no counterexample changed.
- Found and fixed on the way:
  - the done-when test showed that a decision's own feedback case failed whenever another rule that reads history blocks it in a replay; the gate now judges the suggestion's own decisions on the rule being changed (test first)
  - a decided suggestion was shown as `STALE` because its base is no longer active after accepting it; stale is now only for proposed ones (test first)
  - a test for the CLI that reads `VETO_SUGGEST_MIN_SHADOW` started a real server for an empty value, which hung; the case was removed (an empty value is the default)
  - `sed -i` on macOS needs a suffix argument; a CLI test file imports helpers from `tests/learn`, so the CLI tests live there
- Rulings I made:
  - The CLI tests are `tests/learn/test_cli_suggestions.py`, not `tests/test_cli_suggestions.py`: they import the propose-test helpers. Cost if wrong: none.
  - `GET /v1/suggestions/{id}` carries a `shadow` block (checks, disagreements, unexpected, truncated, minimum, clean) computed with the same predicate accept uses, so `show` and `accept` cannot disagree. The plan took the counts from `GET /v1/shadow`, which has no predicate. Cost if wrong: one extra report read per `show`.
  - The suggestion's own decisions are judged on the rule being changed (see above), a change to the gate the plan described. Cost if wrong: a candidate that does not fix a decision's own rule but whose case is blocked by another rule would pass this check; the traces and counterexamples still run.
  - The server also wants the named `rule_id` to be the rule that changed, and checks locked rules first. Cost if wrong: none.
  - The stored version's author is whoever ran `generate`; the activation's actor is the reviewer who accepted. Cost if wrong: `veto policies list` shows the suggester as the version's author.
  - `VETO_SUGGEST_MIN_SHADOW` takes digits only (0 allowed); an empty value is the default; anything else exits 2.
- Deferred minors:
  - `POST .../shadow` re-stores the candidate version it just read (a no-op by design); harmless, could go.
  - The CLI prints reviewers' reasons as typed; a reason with terminal escape codes would reach the admin's terminal.
  - Feedback cases are replayed without the history the decision had, so rules about earlier calls block them (the 3 mismatches above); generating the missing lookup is feature-6 territory.
- Limits you should know: gate results are what the admin client sent (the server checks the rule set, not your traces); the shadow gate is the one thing it cannot be talked out of; one candidate at a time, so suggestions are shadowed one after another; `generate` reads at most 500 decisions; scopes are equality and ceilings only, no agent scopes, lists or ranges on several fields; a suggestion is stale after any publish, even an unrelated one; the minimum of 20 checks needs traffic, and a quiet tool never reaches it (publish by hand then).
- Not done, by design: auto-activation and the watch-and-roll-back loop (feature 8), other templates, suggestions touching several rules, running `generate` inside the server.
- Your steps: push `feat/rule-suggestions`, open the PR and merge it. To try it: set both tokens, approve three similar held calls with `veto approvals approve --scope category --max ... --equals ...`, then `veto suggestions generate --traces <dir>`, `show`, `shadow`, send traffic, `accept`.

### 2026-12-12: Plan for `feat/auto-promote`

- `feat/rule-suggestions` is merged (PR #20). Branched `feat/auto-promote` off main and wrote `docs/superpowers/plans/2026-12-12-auto-promote.md` (7 tasks). Waiting for your OK; one open choice: the default mode `manual` makes feature 7 need `veto auto set TOOL --mode suggest` first.

### 2026-12-12: Bounded auto-activation (`feat/auto-promote`)

- Built, in plan order:
  - migration 008 (`auto_settings`, `auto_activations`, an index on `calls (tool, created_at)`); `AutoSetting`, `AutoActivation`, `CallStats` and their methods in both stores
  - `veto.auto`: `AutoLimits` (strict parse, `scope_problems`, `evidence_problems`), `judge` (error rate and decision-mix shift), `AutoPromoter` (one pass: watch, then promote; never raises)
  - `GET/PUT /v1/auto[/{tool}]`, `GET /v1/auto/activations`, `POST /v1/auto/run` (`dry_run`); `409 mode_manual` on `POST /v1/suggestions` for a tool in manual mode; a timer in `veto serve` (`VETO_AUTO_POLL`, default 30s, 0 off); `WebhookNotifier.event` for `auto_activated` and `auto_rolled_back`
  - `veto auto list|show|set|activations|run [--dry-run]`; `generate` skips manual tools
  - decisions D-051 to D-054, README "Automatic activation"
- Checked (all run in this session):
  - `make lint typecheck test sdk-test` after every commit, last run 1620 passed, 14 skipped; 135 SDK tests passed; `make validate replay` clean (exact_accuracy 1.000). Postgres 18 on port 54329; the migration tests re-create the schema on an empty database.
  - The done-when test (`tests/test_done_when_auto.py`, both stores, a fake clock): two suggestions on one rule, the damaged one inside the limits (category damaged, amount at most 300) and the defective one asking for up to 400. The dry run names the ceiling of the defective one (`400` above `300`); the damaged one starts its shadow run, waits while it is under 60 minutes old, then activates after two hours of clock. A verified damaged 250 is `allow` and every boundary case decides as before. The defective one stays proposed. Then 25 allowed refunds with 10 reported failed: the next pass rolls back (`error rate 40% over 25 results, limit 20%`), the active version is the seed again, every boundary case decides exactly as before the change, the tool is `suggest`, the webhook saw both events, and the next pass has nothing to do.
  - A real run, `veto serve` on Postgres with both tokens, `VETO_AUTO_POLL=1s` and a webhook receiver: `generate` while manual printed `skipped ... manual mode (veto auto set issue_refund --mode suggest)`; after `--mode suggest` it proposed one; `--mode bounded --equals category=damaged --ceiling amount=300` and 25 refunds later the version activated by itself (`sha256:f16dde041f3a`, previous the seed); 250 damaged was `allow`, 251 damaged and 250 late `require_approval`; 25 allowed refunds with 10 failures were rolled back within 3 seconds, 250 damaged was `require_approval` again, the tool was `suggest` set by `auto`, the receiver got `auto_activated` and `auto_rolled_back` (no call arguments), and the server log had no traceback and neither token.
- Found and fixed on the way:
  - the mode gate broke feature 7's tests and its done-when test (they now set the tool to `suggest` first, through one helper)
  - the Postgres test fixture truncated too few tables for the new foreign-free tables (two contract tests saw an earlier test's activation); every TRUNCATE now lists `auto_settings, auto_activations`
  - a PUT with a tool name like `has space` was accepted; the tool must be a plain id (test first)
  - a lint rule (`SIM105`) and a mypy `Any` return in the limits code
- Rulings I made:
  - Limits are stored whenever they are given, not only for `bounded` (the plan said only bounded): a rollback sets `suggest` and must keep them so `--mode bounded` turns it back on. Cost if wrong: a `suggest` tool carries limits that do nothing.
  - The watch judges with the limits the activation recorded, not the current setting, so editing the setting during a watch changes nothing about an activation already running. Cost if wrong: tightening limits does not shorten a running watch (roll back by hand).
  - `veto auto set` without limit flags keeps the stored limits, and a flag replaces only the argument or number it names. Cost if wrong: none, `--equals` for an argument replaces its whole list.
  - `generate` reads `GET /v1/auto` and fails if it cannot, rather than guessing the mode.
  - The promoter treats "the shadow run started" as the tool's turn for the pass; later suggestions of the same tool wait.
  - The tool in `PUT /v1/auto/{tool}` must match the plain id pattern the check route uses.
  - The default `VETO_AUTO_POLL` is 30s, so the pass runs on every server by default; with no `bounded` tool it is one settings read.
- Deferred minors:
  - `veto auto set` reads the setting and then writes it: two admins at once could overwrite each other's limits (last write wins).
  - A rolled-back suggestion stays `accepted`; only the activation record says it was rolled back.
  - The promoter's pass lists up to 500 proposed suggestions and 500 watched activations per pass.
- Limits you should know: publish, suggestion decision and activation record are three writes, so a crash between them leaves a published version with no record and no watch; the same change cannot be suggested again after a rollback (a candidate version is unique in any status), so use `veto policies` by hand; the shadow slot is shared, so a person using it delays the promoter; a quiet tool is confirmed but not judged; no organization scope; only narrowing suggestions are automatic.
- Not done, by design: automatic `hold` suggestions, several automatic changes per tool at once, `generate` inside the server, per-limit history.
- Your steps: push `feat/auto-promote`, open the PR and merge it. To try it: `veto auto set TOOL --mode suggest`, approve three similar held calls with `--scope category`, `veto suggestions generate --traces <dir>`, then `veto auto set TOOL --mode bounded --equals category=damaged --ceiling amount=300`, set `VETO_APPROVAL_WEBHOOK` to be told, and watch `veto auto run --dry-run` and `veto auto activations`.

### 2026-12-14: Plan for `feat/easy-start`

- Adoption work after comparing Veto with Salus: roadmap `docs/superpowers/plans/2026-12-14-adoption-roadmap.md` (five phases; voice gateway and TypeScript SDK out, hosted Veto later), phase 1 plan `docs/superpowers/plans/2026-12-14-adoption-phase1-start.md`. `feat/easy-start` is branched from `docs/adoption-plan` because those plans are not on main yet.

### 2026-12-14: Easy start (`feat/easy-start`)

- Built: observe mode (`VETO_MODE`, migration 009, `observed` on `/v1/check` and in the SDK); the `veto-server` package with the starter rules inside and a zero-config `veto serve`; `veto init` and `.env` loading; `publish-server.yml` and `publish-image.yml`; D-055, D-056, README "Observe first".
- Checked: `make lint typecheck test sdk-test` after every commit; Postgres run of state, api and auto tests; the built wheel installed in a clean venv, started from an empty folder, and a refund of 900 was blocked (`scripts/smoke_wheel.py`); `tests/test_done_when_easy_start.py` runs init, a real server and the SDK in enforce and observe.
- Not run: `scripts/smoke_image.py` (Docker daemon was off) and the two workflows (they run on the first release).
- Your steps: merge `docs/adoption-plan` first, then push `feat/easy-start` and merge. Before the first release add a pending trusted publisher for `veto-server` on PyPI, tag nothing by hand: bumping the version on main starts `publish-server`.

### 2026-12-14: Dashboard (`feat/dashboard`)
- `/ui` serves a static dashboard from the wheel (Held with user history, Calls with receipts, Rules, Suggestions and hints). Admin API: `GET /v1/admin/calls`, `/v1/admin/calls/{id}`, `/v1/admin/hints`; `/v1/approvals` items carry `agent_id` and `user_history`; `/healthz` reports `mode`. Migration 010 indexes user history. D-057, D-058.
- Checked in a real browser: sign-in, approve and "approve all like this", no CSP violations. Not yet done: phone-width pass and the visual-QA fix list.
- Your steps: push `feat/dashboard` and merge. A release needs `version` 0.2.0 in `pyproject.toml`.

### 2026-12-14: Integrations (`feat/integrations`)
- `veto-guard` 0.4.0: async `@run.guard`; `protect` / `run_tool_calls` / `arun_tool_calls` for OpenAI and Anthropic tool calls; `veto_guard.langchain` (real `StructuredTool` and LangGraph `ToolNode` in tests); `veto_guard.crewai` (fake module only); `veto-mcp-proxy` (also run through a real MCP client and a real MCP server by hand). Examples in `examples/`. D-059.
- Also fixed: tests ignore a `.env` in the repo root (a `veto init` in a clone broke 8 CLI tests).
- Your steps: push, merge. Merging publishes `veto-guard` 0.4.0 (publish-sdk runs on a version bump).

### 2026-12-14: Next step on a rule (`feat/rule-fix-hint`)
- Rules take an optional `fix: {tool, hint}`; it rides on violations through `/v1/check`, both stores and the admin receipt (and the dashboard drawer); `veto-guard` 0.5.0 `for_model()` says "Next step: call lookup_order. ..." Starter rule `refund-requires-order-lookup` has one. D-060.
- Live check with local qwen2.5:7b: after a blocked refund the model called `lookup_order` 8 of 8 times with the fix, 0 of 8 without.
- Your steps: push, merge. Merging publishes `veto-guard` 0.5.0. Server `veto-server` is not bumped.


### 2026-12-14: Docs site and public numbers (`docs/quickstart-site`)
- `/docs/` has 17 pages (sidebar from `ui/src/data/docs.json`), moved from the README, plus four integration pages. `/start/` is rendered from `quickstart.json`, and `scripts/check_quickstart.py` runs every block in a clean virtualenv in CI (`quickstart.yml`: wheels on each PR, PyPI by hand). `/numbers/` shows the benchmark and eval tables with their commands and caveats. README is about 70 lines. D-061.
- Removed `tests/test_ui_snippets.py` (it cut snippets out of the old page; the check script replaces it).
- Your steps: push, merge (merging deploys the site). `veto-server` is not on PyPI yet, so the live quickstart's `pip install veto-server` fails until you publish it; then run the quickstart workflow with `source=pypi`.

### 2026-12-15: Launch video for social (`veto-video/`, not committed)
- Remotion project, 41 s, two cuts in `veto-video/out/`: `veto-1920x1080.mp4`, `veto-1080x1920.mp4`, plus thumbnails and `share-copy.txt`. Third version; the text-heavy v1 and the chatbot-refund v2 were rejected and deleted.
- Story: a hidden comment in a GitHub issue makes an agent read `.env` and post it out; with Veto the post is blocked. Then a 3:07am prod delete held for a person, then a zoom from readable disasters to ~1,000 agents. Logo and closing page unchanged from v1.
- Every block and hold shown is a case in `veto-video/proof/scenes.jsonl`; `veto-video/proof/run.sh` replays them on the real engine against `proof/policies/launch.yaml` (23/23). These rules are not in the starter set.
- `src/timing.ts` drives motion and sound; `npm run render` rebuilds both. `remotion.config.ts` points at Playwright's headless Chromium. Remotion's ffmpeg has no `freezedetect`; check for still stretches by diffing extracted frames.
- Your steps: watch with sound, decide whether to commit `veto-video/`.
