# Benchmarks and Packaging Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure Veto honestly (engine microbenchmarks and end-to-end load on both stores), fix the per-check history cost D-019 deferred here, ship a Docker image, and turn the README into a user-facing one.

**Architecture:**
- `pytest-benchmark` covers the engine matrix.
- `loadtest/check.js` (k6) drives realistic lookup, refund and report runs at fixed arrival rates. It runs from the `grafana/k6` Docker image when k6 isn't installed.
- A multi-stage `Dockerfile` installs from `uv.lock`.

**Spec:** `docs/BUILD_SPEC.md` section 18 and Part 7. Roadmap: Part 7. D-019.

## Global Constraints

- Every number in the docs names the command, date, git commit, hardware, Python version, `cel-expr-python` version, store, policy count and rps. No targets are stated as results. If the load generator is the bottleneck, say so.
- D-009 (no evaluation timeout) is justified by the slowest benchmark case, recorded.
- The image is based on `python:3.12-slim`, runs as a non-root user, and uses `veto serve` as its entrypoint, binding `0.0.0.0` inside the container. The unauthenticated warning is printed.
- `docs/BUILD_SPEC.md` moves to `docs/BUILD_SPEC.md`, and every reference to it is updated.

## Review Focus

1. **Benchmark honesty:** each benchmark must evaluate the policies it claims. With 20 policies, all 20 apply to the call, which is asserted in the test, and the decision is asserted.
2. **Load test validity:** every k6 run checks status codes and decisions, so an error storm cannot look like a fast p99. Each virtual run uses a unique run_id, so history doesn't grow without bound across iterations by accident.
3. **The D-019 optimization changes no decision:** the property tests and the replay gate still pass, and an equivalence test compares the optimized activation input with the original conversion over random histories.
4. **Docker:** the image runs without the repo mounted. Policies are baked in at `/app/policies` and can be overridden with a volume. The container stops on SIGTERM within a few seconds (PID 1 signal handling).
5. **The quickstart works from a clean checkout:** I follow the README steps in a fresh clone in scratch, verbatim.

---

### Lane A (me): benchmark matrix and profile
- `tests/bench/test_engine_bench.py`: history 0, 10, 100 and 1000, crossed with 1, 5 and 20 applicable policies (from `tests/bench/policies_N.yaml`, generated deterministically in the test). Each case asserts how many policies applied.
- `make bench` writes JSON to `.benchmarks/`, which is gitignored. The numbers go to BENCHMARKS.md by hand, with the command.
- Profile the history-100 case to split activation build from evaluation.

### Lanes B and C (agent, worktree): k6 script and Dockerfile
- `loadtest/check.js`: `constant-arrival-rate`, with RATE, DURATION and BASE_URL from env. Each iteration runs a lookup check, a result report and a refund check on a fresh run_id. Checks assert 200/204 and `decision == allow`. Thresholds are reported, not enforced. Add `make loadtest`, plus a `loadtest/README.md` covering Docker-based k6 on macOS (`host.docker.internal`).
- `Dockerfile` (multi-stage, uv, `--frozen`, non-root), `.dockerignore`, and `make docker-build` / `make docker-run`. Add a test (integration, skipped without Docker) that builds the image, runs it, checks `/healthz`, checks for the warning on stderr, and stops it with SIGTERM.

### Then in order
- **T7.4:** run the benchmarks and k6 (memory, then Postgres, at 100, 500 and 1000 rps for 60 s each), and write `docs/BENCHMARKS.md`.
- **T7.5:** D-019. Cache the converted CEL value of each history entry and attempt, keyed by the entry object. Write the equivalence test first. Re-run the benchmarks and the load test, and record before and after. Update D-019.
- **T7.6:** a user-facing README, `docs/BUILD_SPEC.md`, and a release checklist in PROGRESS (PyPI publish, tag `v0.1.0`, where to deploy).
