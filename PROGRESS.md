# Veto Progress

Running record of what has been done, decided, and what comes next. Update it at the end of every session and every branch. Append to the log at the bottom; never delete old entries.

## How to resume in a new session

If the chat is lost, start a new Claude Code session in this repo and say:

> Read `PROGRESS.md`, then `docs/Veto.md` (the spec) and `docs/superpowers/plans/2026-11-29-veto-roadmap.md` (the process). Continue from "Next step".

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
| `docs/Veto.md` | The build spec: what to build and the acceptance criteria |
| `docs/superpowers/plans/2026-11-29-veto-roadmap.md` | The process: branches, lanes, skills, summary format, your manual steps |
| `docs/superpowers/plans/<date>-<topic>.md` | The detailed plan for each branch, written when that branch starts |
| `docs/DECISIONS.md` | Design decisions with reasons (created on the first branch) |
| `docs/explainer/veto-explained.html` | Local copy of the explainer page. The live version is https://claude.ai/artifact/4QHrMTWCqEBMPb4sdsZNfF |
| `CLAUDE.md` | Hard rules for Claude. Currently: never merge to main |

## Current state

- **Phase:** Part 0 (project scaffold) done on `chore/project-scaffold`, waiting for you to push and merge.
- **Current branch:** `chore/project-scaffold` (17 commits ahead of `main`).
- **Next step:** after you merge, cut `feat/policy-engine` from the updated `main` and start Part 1 per the roadmap.
- **Blocked on:** you pushing and merging `chore/project-scaffold`.

## Branch status

| Part | Branch | Status | Pushed | Merged |
|---|---|---|---|---|
| 0 | `chore/project-scaffold` | done | no | no |
| 1 | `feat/policy-engine` | not started | no | no |
| 2 | `feat/check-api` | not started | no | no |
| 3 | `feat/trace-replay` | not started | no | no |
| 4 | `feat/python-sdk` | not started | no | no |
| 5 | `feat/postgres-store` | not started | no | no |
| 6 | `feat/eval-loop` | not started | no | no |
| 7 | `perf/benchmarks-packaging` | not started | no | no |
| 8 | `test/mcp-e2e` | not started | no | no |
| 9 | `feat/demo-ui` | not started | no | no |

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

None yet. Only real measurements go here, with the command, date and hardware.

## Log

### 2026-11-29: Planning

- Read the original spec (`docs/Veto.md`, Go version, 847 lines). Built the explainer page with a live simulator of the five starter policies.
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
