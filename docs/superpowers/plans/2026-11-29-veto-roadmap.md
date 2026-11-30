# Veto Roadmap and Execution Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement each Part, with superpowers:dispatching-parallel-agents only where this roadmap marks lanes as parallel. This file is the roadmap. Each Part gets its own detailed task-by-task plan, written as the first commit of that Part's branch. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build Veto (spec: `docs/BUILD_SPEC.md`) in ten sequential Parts, one branch each, ending with a real MCP end-to-end test and a demo UI.

**Architecture:** One Python service (FastAPI, single asyncio process) with a pure CEL policy engine (`cel-expr-python`), memory then Postgres stores, a `veto test` trace replayer, a `veto-guard` SDK, a guarded MCP server, and a demo web UI that talks to Veto through server-side routes.

**Tech Stack:** Python 3.12, FastAPI, pydantic v2, cel-expr-python==0.1.4, psycopg 3, pytest, hypothesis, httpx, uv, ruff, mypy, Docker, k6, official `mcp` SDK, and a web stack chosen by the `awwwards` skill in Part 9.

**Spec:** `docs/BUILD_SPEC.md`. The spec decides what to build. This roadmap decides the order and the process. If they disagree, the spec wins and the roadmap gets fixed.

## Global Constraints

- Python >= 3.12. CI runs 3.12. `cel-expr-python` pinned `==0.1.4`.
- Dependencies only from spec section 6; any addition gets a `DECISIONS.md` entry.
- No numbers in docs unless a command produced them, with the command, hardware, and date next to them.
- No paid API keys. No LLM in the decision path. The demo agents (Parts 6 and 8) replay with no network.
- Docs and comments: no emojis, no em dashes, no marketing language.
- Server binds `127.0.0.1` by default. The SDK never imports `veto`. `mcp_demo/` and `ui/` are never imported by `veto` or `veto_guard`.
- Out of scope unless the human asks: spec section 3.
- "Part N" is an internal planning label only. It never appears in branch names, commit messages, or code.

## Review Focus

The five failure modes most likely to bite a real user that no listed acceptance criterion pins. Each one gets a test in the Part named.

1. **`500` vs `500.0` in args** (Part 1): the int and float forms must give the same decision under every starter policy.
2. **Two concurrent checks with the same idempotency key** (Part 2): exactly one record is created, and both responses carry the same `call_id`.
3. **Two concurrent result reports for one call** (Part 2): one gets 204 and the other 409. No double write.
4. **Deeply nested or huge JSON args** (Part 2), for example 10,000 levels of nesting under 1 MiB: the response is 400 `invalid_request`, never 500, and the server stays up.
5. **Guarded functions with `*args`/`**kwargs` or non-JSON return values** such as `datetime`, `set`, or `bytes` (Part 4): the agent never crashes. Args serialize via `default=str`, and the result report degrades to `{"value": "<str>"}`.

---

## Branches

Conventional `type/topic` names, each cut from the latest `main`:

| Part | Branch | Plan file |
|---|---|---|
| 0 | `chore/project-scaffold` | `docs/superpowers/plans/<date>-project-scaffold.md` |
| 1 | `feat/policy-engine` | `...-policy-engine.md` |
| 2 | `feat/check-api` | `...-check-api.md` |
| 3 | `feat/trace-replay` | `...-trace-replay.md` |
| 4 | `feat/python-sdk` | `...-python-sdk.md` |
| 5 | `feat/postgres-store` | `...-postgres-store.md` |
| 6 | `feat/eval-loop` | `...-eval-loop.md` |
| 7 | `perf/benchmarks-packaging` | `...-benchmarks-packaging.md` |
| 8 | `test/mcp-e2e` | `...-mcp-e2e.md` |
| 9 | `feat/demo-ui` | `...-demo-ui.md` |

## How every branch runs

The same loop runs for every Part. Steps marked (you) are the human's. Everything else is automated.

- [ ] **1. Cut the branch.** Run `git checkout main && git pull` (once `origin` exists), then use superpowers:using-git-worktrees to cut the branch from the table above.
- [ ] **2. Write the branch plan.** Use superpowers:writing-plans, working against the code as it exists now and using the tasks below. Commit: `docs: add implementation plan for <topic>`.
- [ ] **3. Build.**
  - **Sequential tasks:** one implementer subagent per task, with a reviewer subagent after each (superpowers:subagent-driven-development).
  - **Parallel lanes** (only where marked below): first, one `chore:` commit changes the files every lane needs (`pyproject.toml` deps, `Makefile`, CI, `conftest.py`). Then one agent per lane runs with `isolation: "worktree"`, based on the branch HEAD, touching only its own files. Lanes land one at a time with `git cherry-pick`, with a full test run and a reviewer after each.
  - **Every implementer:** follows superpowers:test-driven-development, and uses superpowers:systematic-debugging on any failure.
- [ ] **4. Verify.** Use superpowers:verification-before-completion: run `make lint typecheck test` plus this Part's acceptance commands, and keep the real output.
- [ ] **5. Final review.** One whole-branch reviewer on the most capable model. Handle its feedback with superpowers:receiving-code-review. Fixes land as new commits.
- [ ] **6. Update `PROGRESS.md`** (repo root): current state, the branch status row, answered questions, any measured numbers, and a new dated entry appended to the log. Never delete old log entries. Commit: `docs: update progress`. Also update it at the end of any session that stops mid-branch, so a fresh session can resume.
- [ ] **7. Write the end-of-branch summary** (format below), with your manual steps.
- [ ] **8. (you) Push and merge.** Read the summary, do your manual steps, then push the branch to `origin` and merge it into `main` yourself (a PR on GitHub). Claude never pushes and never merges to `main` (hard rule in `CLAUDE.md`). The next branch starts after you say it's merged, from the updated `main`.

### Commit rules

- Small commits, each one doing one thing you can read in under a minute.
- In TDD terms that's one green cycle per commit, test and code together, so every commit passes `make test`.
- Use conventional prefixes: `feat:`, `test:`, `fix:`, `refactor:`, `docs:`, `chore:`, `perf:`, `ci:`.
- Messages say what changed in the product, for example `feat: block refunds above the 500.0 cap`, never "part 1" or "task 3".
- History stays linear: no merge commits, and nothing gets rewritten once committed.

### End-of-branch summary format

Keep it to about 25 lines. Plain words, no walls of text.

```markdown
## <branch>: done

**In one line:** what Veto can do now that it could not before.

**Try it:**
    <one to three commands>   # what you will see

**Built:**
- <up to six bullets, one line each, what and why>

**Proven by:** <count> tests passing (`make test`), plus <acceptance command and its result>.

**Decisions made:** D-0xx <title>: <one line>   (link to DECISIONS.md)

**Commits:** <count> (`git log --oneline main..HEAD`)

**Your manual steps:**
- [ ] <only what you must do yourself>
- [ ] Push: `git push -u origin <branch>`

**Next:** <next branch>: <one line>.
```

---

## The Parts

Parallel lanes are used only where the work is genuinely independent: separate files, no shared interface still being designed, and each lane is big enough to justify its own agent and review. Everything else runs in order. Task ids (T1.1 and so on) carry over into each branch plan.

### Part 0: Scaffold (`chore/project-scaffold`). Sequential.

Too small and too interlinked to split. CI, the Makefile and the package all reference each other.

1. T0.1 `pyproject.toml` (src layout, hatchling, `veto` console script), `uv.lock`, `.gitignore`, `LICENSE`. The first commit also carries the current spec and roadmap edits.
2. T0.2 `src/veto/cli.py` dispatch, FastAPI `/healthz`, `src/veto/logging.py`, with a smoke test. Also checks that `import cel_expr_python` works.
3. T0.3 `Makefile` targets and `.github/workflows/ci.yml` running the same commands.
4. T0.4 `docs/DECISIONS.md` seeded with D-001 to D-009, the folder layout, and the first branch update to `PROGRESS.md`, which already exists at the repo root.

Your manual steps:
- [ ] Install `uv` if missing (`brew install uv`). I'll check first and only ask if it's missing.
- [ ] Confirm the license (MIT unless you say otherwise).
- [ ] Create an empty GitHub repo and add it: `git remote add origin <url>`. Then push this branch.

### Part 1: Policy engine (`feat/policy-engine`). Two parallel lanes, then sequential.

| Lane | Tasks |
|---|---|
| A | T1.1 `veto.policy`: models, YAML load (file or dir), validation errors naming file and policy id, version hash |
| B | T1.2 `veto/engine/cel.py` adapter plus library-behavior probe tests: map and list types, timestamps, int vs float, raised error vs `ERROR` value, non-bool result. Results go into DECISIONS. |

Then in order:
- T1.3 `Engine.evaluate`: applicability, combination, `on_error`, slow-eval warning, starter policy tables, and Review Focus item 1
- T1.4 hypothesis property test and benchmark baseline
- T1.5 the `veto validate` command

Your manual steps:
- [ ] Read the new DECISIONS entries. The CEL behavior findings are interview material.

### Part 2: Check API and memory store (`feat/check-api`). Two parallel lanes, then sequential.

| Lane | Tasks |
|---|---|
| A | T2.1 memory store: `Store` protocol, per-run lock, idempotency, call index, the 50-way concurrency test, and Review Focus items 2 and 3 |
| B | T2.2 API shell against a fake store: strict pydantic models, error handlers (never 422), body-size middleware, JSON log middleware, and Review Focus item 4 |

These are independent because the `Store` protocol in spec section 11 is fixed before either lane starts. The prep commit adds it as `veto/state/base.py`.

Then in order:
- T2.3 wire the endpoints to the real store and engine, `veto serve` config, the loopback warning, lifespan shutdown
- T2.4 the curl walkthrough script

Your manual steps:
- [ ] Optional: run `scripts/walkthrough.sh` and watch a refund get blocked.

### Part 3: Trace replay and CI gate (`feat/trace-replay`). Sequential.

The traces and the runner are small, and the runner's tests use the traces.

1. T3.1 the trace loader and runner on the memory store
2. T3.2 metrics with null denominators, text and `--json` output
3. T3.3 10 to 20 hand-written traces plus the failing fixture
4. T3.4 the `veto test` CLI, threshold flags, exit codes, and the CI step

Your manual steps:
- [ ] **Review the hand-written trace labels.** Labels must come from a human, never from running Veto. I'll draft them with a `note` on each, and you confirm or change them. About 15 minutes.

### Part 4: Python SDK (`feat/python-sdk`). Sequential.

`@run.guard` is built directly on the client's `check` and `report`, so splitting them would mean designing against a guess.

1. T4.1 `Veto`, `Run`, `check`, `report`, and the exceptions
2. T4.2 retries with a reused idempotency key, fail-open and fail-closed
3. T4.3 `@run.guard`: signature binding, `functools.wraps`, result shaping, the report-never-masks rule, and Review Focus item 5
4. T4.4 `examples/support_agent.py`, the integration test against a real `veto serve`, the no-import-of-`veto` check, and `uv build sdk/python`

Your manual steps:
- [ ] Optional now, required by Part 7: create a PyPI account and turn on 2FA.

### Part 5: Postgres store (`feat/postgres-store`). Two parallel lanes, then sequential.

| Lane | Tasks |
|---|---|
| A | T5.1 `docker-compose.yml`, `make db-up` / `db-down`, the migrations runner, `001_init.sql` |
| B | T5.2 the store contract test suite parametrized over a store factory, which already passes on the memory store |

Then in order:
- T5.3 the Postgres store (pool, transaction, `FOR UPDATE`, `seq = max+1`), `--store postgres`, `/healthz` ping
- T5.4 the CI Postgres service, a restart-persistence test, and a same-decisions-on-both-stores test

Your manual steps:
- [ ] **Install and start Docker Desktop** before this branch starts. If it's not running, I stop and tell you.
- [ ] Run `make db-up` once to confirm Postgres starts. If port 5432 is taken, tell me and I'll change it.

### Part 6: Simulator and eval loop (`feat/eval-loop`). Two parallel lanes, then sequential.

| Lane | Tasks |
|---|---|
| A | T6.1 `sim/generate.py`: seeded, six fault types, the boundary cases with their labels from spec section 16 |
| B | T6.2 `sim/demo_agent.py`: OpenAI-compatible client over httpx, guarded fake tools, `--record` / `--replay`, a cassette-to-trace converter |

Then in order:
- T6.3 the first `veto test` run, recorded in `EVAL_LOG.md`
- T6.4 one full error-analysis iteration with before and after numbers. This needs you.

Your manual steps:
- [ ] **Pick an LLM endpoint for recording**: either Ollama locally (`brew install ollama`, then pull a small tool-calling model), or a free-tier key in `.env`, which is never committed.
- [ ] Run the record command I give you once. The cassette gets committed, and CI replays it.
- [ ] **Make the eval-loop calls with me**: for each mismatch group, decide whether it's a policy bug, a label bug or a real gap. These are your decisions to defend in interviews.

### Part 7: Benchmarks and packaging (`perf/benchmarks-packaging`). Three parallel lanes, then sequential.

| Lane | Tasks |
|---|---|
| A | T7.1 the `pytest-benchmark` suite (history sizes 0, 10, 100 and 1000, with 1, 5 and 20 policies) |
| B | T7.2 `loadtest/check.js` k6 script |
| C | T7.3 multi-stage `Dockerfile`, non-root, plus a docker quickstart |

Then in order:
- T7.4 run everything on your machine and fill `BENCHMARKS.md`
- T7.5 the user-facing README, moving the spec to `docs/BUILD_SPEC.md`, and the release checklist

Your manual steps:
- [ ] Install k6 (`brew install k6`) if missing.
- [ ] Close heavy apps while the load tests run, so the numbers are honest.
- [ ] **Publish `veto-guard` to PyPI**: create an API token and run the publish command I give you.
- [ ] Tag `v0.1.0` and push the tag.

### Part 8: Real MCP end-to-end test (`test/mcp-e2e`). Sequential, then two parallel lanes.

T8.1 `mcp_demo/server.py`: FastMCP over stdio, three guarded tools over a fake store, one session maps to one run, Veto exceptions become `isError` tool results. Both lanes below depend on it.

| Lane | Tasks |
|---|---|
| A | T8.2 `mcp_demo/client_test.py`: subprocess lifecycle for `veto serve` plus the MCP server, then the seven scenarios over real `tools/call` (tool results, run decisions, the fake store untouched on block, the session still alive after a block) |
| B | T8.3 `mcp_demo/agent.py`: tool discovery via `tools/list`, record and replay, and the MCP cassette converted to a trace that passes `veto test` |

Your manual steps:
- [ ] Optional, a strong demo: add the server to an MCP desktop client's config (I'll give you the JSON snippet). Then ask it to refund an order without looking it up, and watch Veto refuse.
- [ ] Record one MCP agent cassette with your LLM endpoint, the same as in Part 6.

### Part 9: Demo UI (`feat/demo-ui`). The awwwards concept first, then two parallel lanes, then sequential.

The `awwwards:awwwards` skill drives this Part: concept, art direction, stack, motion and visual QA. The branch plan is written after its concept step.

| Lane | Tasks |
|---|---|
| A | T9.1 data layer: route handlers proxying to Veto (`/api/check`, `/api/result`, `/api/runs/[id]`), a reachability probe, the static-mode fallback, and a build step copying `veto test --json`, `BENCHMARKS.md` numbers and recorded runs into `ui/data/` |
| B | T9.2 visual system and sections per the awwwards concept: hero, live simulator, policies, evidence (eval and benchmarks), how it works, footer |

Then in order:
- T9.3 connect the live simulator to the data layer
- T9.4 the awwwards QA pass: phone width, reduced motion, accessibility, performance, with the findings fixed

Your manual steps:
- [ ] Install Node LTS if missing (`brew install node`).
- [ ] Pick where to host it, if anywhere: a static deploy with recorded runs, or local only. Creating a hosting account and connecting the repo is yours.
- [ ] Record a 30-second screen capture of the live demo for the README and LinkedIn. QuickTime works.
- [ ] Fill in the resume bullets' blanks with the real numbers from `EVAL_LOG.md` and `BENCHMARKS.md`.

---

## Where parallelism is and is not used

| Part | Mode | Why |
|---|---|---|
| 0, 3, 4 | sequential | small, or each task builds on the previous one's interface |
| 1, 2, 5, 6 | two lanes, then sequential | each pair touches separate files behind an interface that is fixed before the lanes start |
| 7 | three lanes | benchmarks, the load test and the Dockerfile are fully independent |
| 8 | sequential, then two lanes | both lanes need the server first |
| 9 | concept, then two lanes | the data layer and the visuals meet only at a typed data contract |

If cherry-picking a lane conflicts, the orchestrator resolves it in a new commit and notes the cause in `PROGRESS.md`.
