# Veto

Veto stops AI agents from making bad tool calls. It is a small service that sits between an agent and its tools. Before each tool call runs, the agent asks Veto. Veto evaluates the call against policies written as code and answers `allow`, `block`, or `require_approval`. Every decision is logged.

Example: an agent calls `issue_refund` without ever looking up the order. Veto blocks the call because the policy "a refund must follow a successful `lookup_order` for the same order in this run" is violated. Nothing was refunded.

Status: pre-alpha. See `PROGRESS.md` for the current Part.

Language: Python end to end (server, engine, SDK, simulator, tests). An earlier draft of this spec targeted Go; it is in git history. Why Python was chosen is recorded as D-008.

---

## 0. How to use this document (read first, Claude Code)

This README is the build spec. Follow it in order, one Part at a time.

Working agreement:

1. **One Part at a time.** Build Part N completely (all tasks, all acceptance criteria) before starting Part N+1. Stop at the end of each Part and wait for the human to approve the merge.
2. **Git:** small atomic commits with conventional-commit messages, one per green TDD cycle (test and code together), plus separate `docs:` / `chore:` commits. Aim for diffs a reader understands in under a minute. History on each branch is linear: no merge commits inside a branch.
3. **Branching:** every Part, including Part 0, goes on its own branch cut from the latest `main`, with a conventional `type/topic` name from the roadmap (for example `feat/policy-engine`). "Part N" is an internal label and never appears in branch names or commit messages. Claude Code never pushes and never merges to `main` (hard rule in `CLAUDE.md`); the human pushes the branch to `origin` and merges it after approving the end-of-branch summary.
4. **Process:** the execution workflow (per-Part plans, parallel agents, review gates, end-of-branch summary format) is in `docs/superpowers/plans/2026-11-29-veto-roadmap.md`. Follow it.
5. **Update `PROGRESS.md` (repo root) at the end of every session and every branch.** It is the running record: current state, branch status, open questions, measured numbers, and an append-only dated log. A new session with no chat history must be able to resume from it alone.
6. **Metrics must be real.** Never invent, estimate, or round up a number. Latency, throughput, precision, and recall go in docs only after a command produced them, and the command, hardware, and date go next to them. If a number has not been measured, write "not measured yet".
7. **Scope discipline.** Section 3 lists what is out of scope for now. Do not build auth, tenants, dashboards, approval workflows, queues, or anything in the backlog (section 19) unless the human asks. If something in scope is ambiguous, pick the simplest reading, record the choice in `docs/DECISIONS.md`, and keep going. Ask only when a wrong guess would cost more than a day.
8. **Log design decisions** in `docs/DECISIONS.md` (template in section 22) when you choose between real alternatives. The human must be able to defend every choice in an interview, so write the reason in plain words.
9. **Dependencies:** only those in section 6 unless you have a strong reason. If you add one, record why in `DECISIONS.md`.
10. **Environment assumptions:** Python 3.12+ (3.12 is the CI version), macOS or Linux. `cel-expr-python` ships prebuilt wheels for CPython 3.10 to 3.14 on macOS and Linux (x86_64 and arm64); Windows is not a target. Docker may or may not be available. If Docker is unavailable when you reach Part 5, stop and say so instead of working around it.
11. **Style:** no emojis, no em dashes, no marketing language in docs or comments. Plain, specific sentences. Type hints on all public functions.
12. **No paid API keys anywhere in this project.** Nothing in the core depends on an LLM. The optional demo agents (Parts 6 and 8) must work with a free or local OpenAI-compatible endpoint and must also work in replay mode with no network at all.

---

## 1. What Veto does

```
 agent  ->  tool wrapper (Veto SDK)  ->  POST /v1/check  ->  Veto
                                                              |  load run history
                                                              |  evaluate policies (CEL)
                                                              |  combine violations
                                                              |  record decision
        <-  allow | block | require_approval  <---------------+
 if allow: run the real tool, then POST /v1/calls/{id}/result
```

Two calls per tool invocation: `check` before, `result` after. The result report is what lets later policies say "the lookup actually succeeded".

Design principles:

- **Deterministic and fast.** No LLM in the decision path. Same call plus same history plus same policies gives the same decision. This is what makes it testable and cheap.
- **Policy as code.** Policies are YAML files with CEL expressions. They live in git and are tested in CI by replaying recorded traces.
- **Fail closed by default.** If a policy expression errors at runtime, the call is treated as violating that policy. If the SDK cannot reach Veto, it raises by default.
- **Pure engine.** The `veto.engine` package does no I/O and has no async code. The HTTP server and the replay tester both call it, so what you test is what you run.

---

## 2. Scope for now

In scope (Parts 0 to 9):

- Policy loading, validation, and a CEL-based engine
- HTTP check/result API with per-run state, idempotency, and safe concurrency
- In-memory store, then a Postgres store behind the same interface
- `veto` CLI: `serve`, `validate`, `test`
- Trace replay tester with precision and recall reporting
- Python SDK (`veto-guard`)
- Fault simulator and labeled trace set, optional demo agent
- Benchmarks and a Dockerfile
- A small guarded MCP server and an end-to-end test with a real MCP client (Part 8)
- A demo web UI that shows Veto working live (Part 9)

## 3. Out of scope for now (do not build)

- Authentication, API keys, tenants, users, rate limiting of clients
- Dashboard or policy editor (the Part 9 demo UI is a showcase, not an admin tool: no login, no editing policies)
- Approval workflow (the `require_approval` decision exists and is returned, but nothing resolves it yet)
- Message queues, async audit pipeline, Redis
- Generic MCP proxy mode that wraps any third-party MCP server (Part 8 builds one guarded MCP server, not a proxy), GraphQL, gRPC
- Cross-run budgets (for example daily spend per agent)
- Hot reload of policies (restart to apply changes)
- Multi-language SDKs, async SDK
- Multiple server worker processes (see section 5)
- Public deployment

Because there is no auth, the server binds to `127.0.0.1` by default. If `--addr` binds a non-loopback address, print a loud warning at startup that the API is unauthenticated.

---

## 4. Glossary

- **Run**: one execution of an agent. Identified by a client-chosen `run_id`. Policies see only the history of the current run.
- **Call**: one tool invocation the agent wants to make: a tool name plus JSON arguments.
- **Decision**: `allow`, `block`, or `require_approval`.
- **Violation**: a policy whose `violation` expression evaluated true (or errored) for a call.
- **History**: earlier calls in this run that were allowed (so they may have executed), with their status and reported result.
- **Attempts**: all earlier calls in this run including blocked ones.
- **Policy version**: a hash of the loaded policy files, returned with every decision so a decision can be tied to the exact rules that produced it.

---

## 5. Architecture

One Python package (`veto`) served by one process, modular inside:

```
src/veto/cli.py          CLI entrypoint (serve, validate, test)
src/veto/policy/         YAML loading, validation, versioning
src/veto/engine/         CEL compile + evaluate + combine decisions (pure, sync, no I/O)
src/veto/state/          Store protocol; memory impl (Part 2), postgres impl (Part 5)
src/veto/api/            FastAPI app, request models, error format, logging middleware
src/veto/replay/         Trace runner used by `veto test`
src/veto/config.py       Flags + env parsing
sdk/python/              veto_guard package (separate distribution, depends only on httpx)
sim/                     fault simulator + optional demo agent
testdata/traces/         labeled JSONL traces
policies/                starter policies
loadtest/                k6 load test script
docs/                    DECISIONS.md, EVAL_LOG.md, BENCHMARKS.md
```

The server package and the SDK are separate distributions. The SDK must never import from `veto`, so agent projects can install `veto-guard` without pulling in FastAPI or CEL.

Hot path for `POST /v1/check`:

1. FastAPI parses and validates the request (pydantic model, strict, extra fields forbidden).
2. `await store.check(...)`: take exclusive access to the run, handle idempotency, load history, call the pure engine, persist the new call record, release.
3. Return the decision.

Evaluate-and-append must be atomic per run. Two concurrent checks for the same `run_id` must not both see the same history and both get appended with the same sequence number. Different runs never block each other.

Concurrency model:

- The server is one asyncio process (uvicorn, one worker). Handlers are `async def`.
- `Engine.evaluate` is synchronous and CPU-bound. It runs inline on the event loop inside the per-run critical section. That blocks the loop for the duration of one evaluation. This is acceptable only because evaluation is expected to take microseconds; Part 7 measures it. If measurements show otherwise, revisit (record in `DECISIONS.md`).
- The memory store lives in one process's memory. Running several worker processes would give each its own copy of every run and break per-run atomicity. That is why multiple workers are out of scope. Cross-process safety comes from the Postgres store (row lock with `SELECT ... FOR UPDATE`), and running more than one process is a backlog item.

Do not optimize before measuring. Postgres reads history from the database on every check in Part 5. Caching comes only if Part 7 numbers show it is needed.

---

## 6. Tech stack and allowed dependencies

Server (`veto`):
- `fastapi` with `uvicorn` (standard extras not required). Async handlers.
- `pydantic` v2 for request and response models.
- `cel-expr-python`, pinned to an exact version (`==0.1.4` at time of writing). This is Google's official CEL for Python, maintained by the CEL team, wrapping the production C++ implementation. It is pre-1.0, so pin it and upgrade deliberately.
- `pyyaml` for policy files (`yaml.safe_load` only, never `yaml.load`).
- `python-ulid` for IDs.
- `psycopg[binary]` v3 and `psycopg_pool` (Part 5 only). Async API.
- stdlib `logging` with a small JSON formatter written in `veto/logging.py`. No logging library.
- stdlib `argparse` for the CLI.

SDK (`veto-guard`): `httpx` only.

MCP (Part 8): the official `mcp` Python SDK (server via `FastMCP`, client via `ClientSession` over stdio). Lives only in `mcp_demo/`, never imported by `veto` or `veto_guard`.

Demo UI (Part 9): stack chosen by the `awwwards` skill at that Part (Next.js by default). Node LTS. Lives only in `ui/`. It talks to Veto through its own server-side route handlers, so the Veto API needs no CORS and stays loopback-only.

Tests and tooling:
- `pytest`, `pytest-asyncio`, `hypothesis` (property-based fuzzing), `pytest-benchmark` (Part 7).
- `httpx` (also used as the in-process ASGI test client via `httpx.ASGITransport`).
- `ruff` (lint and format), `mypy` (strict on `veto.engine` and `veto.policy`, normal elsewhere).
- `uv` for environments and running commands. Build backend: `hatchling`.
- Makefile, GitHub Actions, Docker (Part 5 and 7), `k6` for load testing (Part 7).

---

## 7. Repository layout (target)

```
veto/
  README.md
  PROGRESS.md
  LICENSE
  Makefile
  pyproject.toml             (server package "veto", src layout)
  uv.lock
  Dockerfile                 (Part 7)
  docker-compose.yml         (Part 5)
  .github/workflows/ci.yml
  src/veto/{__init__.py,cli.py,config.py,logging.py}
  src/veto/{policy,engine,state,api,replay}/
  src/veto/state/migrations/*.sql   (Part 5)
  tests/{policy,engine,state,api,replay}/
  policies/starter.yaml
  testdata/traces/handwritten/*.jsonl
  testdata/traces/generated/*.jsonl
  testdata/fixtures/failing.jsonl
  sdk/python/{pyproject.toml,veto_guard/,tests/}
  sim/{generate.py,demo_agent.py,README.md}
  examples/support_agent.py
  loadtest/check.js
  mcp_demo/{server.py,client_test.py,agent.py,README.md}   (Part 8)
  ui/                        (Part 9)
  docs/{DECISIONS.md,EVAL_LOG.md,BENCHMARKS.md}
```

License: ask the human; default to MIT if no answer.

---

## 8. Policy format

Policies live in YAML. `--policies` accepts a file or a directory. For a directory, load every `*.yaml` and `*.yml` file in sorted filename order. Policy ids must be unique across all files.

```yaml
version: 1
policies:
  - id: refund-requires-order-lookup      # required, unique, [a-z0-9-_]+
    description: Refund only after a lookup of the same order in this run.   # optional
    tools: [issue_refund]                 # required: exact names, or "*" for all tools
    effect: block                         # required: block | require_approval | warn
    violation: >-                         # required: CEL expression, must evaluate to bool
      !history.exists(h, h.tool == "lookup_order" && h.status == "succeeded")
    message: issue_refund called without a successful lookup_order in this run.  # required
    on_error: violate                     # optional: violate (default) | ignore
```

Semantics:

- A policy applies to a call if the call's tool matches an entry in `tools`. Matching is exact string equality, or `*` for any tool. No other globbing for now.
- The `violation` expression is true when the call should be flagged. Read it as "block this call if ...".
- If evaluation errors at runtime (missing key, type mismatch, non-bool result), behavior follows `on_error`. `violate` (default) records a violation with the policy's effect and `"error": true`. `ignore` skips the policy.
- Decision combination: any violated `block` gives `block`. Otherwise any violated `require_approval` gives `require_approval`. Otherwise `allow`. `warn` violations never change the decision but are returned in the response.
- All violated policies are reported, not just the first. Order violations by policy order in the loaded set.
- Default stance is allow: a call that violates nothing is allowed.

Validation at load time (`veto validate` and `veto serve` both run it; any failure is a startup error with file, policy id, and reason):

- `version` is 1
- ids unique and match the pattern
- `tools` non-empty
- `effect` valid
- `message` non-empty
- CEL expression compiles against the environment below and its return type is bool (check `expr.return_type()`; if the checker reports `DYN`, accept it and rely on the runtime non-bool check, and note this in `DECISIONS.md`)
- `on_error` valid if present
- unknown keys in a policy are an error (catches typos like `efect`)

Policy version: SHA-256 over, for each file in sorted order, the filename and the file bytes. Show the first 12 hex characters prefixed with `sha256:`.

### 8.1 CEL environment

Variables available to every expression:

| Name | Type | Contents |
|---|---|---|
| `call` | map | `tool` (string), `args` (map), `agent_id` (string), `run_id` (string) |
| `history` | list of map | earlier allowed calls: `call_id`, `tool`, `args`, `status` ("allowed", "succeeded", "failed"), `result` (map, empty if none reported), `at` (timestamp) |
| `attempts` | list of map | all earlier calls including blocked: `tool`, `args`, `decision`, `at` |
| `run` | map | `started_at` (timestamp), `call_count` (int, attempts so far, not counting this call) |
| `now` | timestamp | evaluation time, passed in by the caller so replay is deterministic |

Implementation notes for `cel-expr-python` (verify each with a unit test; if the library behaves differently than written here, trust the test, adapt, and record it in `DECISIONS.md`):

- Build one environment at startup:
  ```python
  from cel_expr_python import cel
  M = cel.Type.Map(cel.Type.STRING, cel.Type.DYN)
  env = cel.NewEnv(variables={
      "call": M,
      "history": cel.Type.List(M),
      "attempts": cel.Type.List(M),
      "run": M,
      "now": cel.Type.TIMESTAMP,
  })
  ```
- Compile every policy once at load time with `env.compile(expr)`. Keep the `Expression` objects. Never compile on the request path.
- Evaluate with `expr.eval(activation)`. Build one `env.Activation({...})` per check and reuse it across all applicable policies for that call.
- Timestamps: pass timezone-aware `datetime.datetime` values. The library accepts a datetime only as a top-level variable (`now`), so the adapter converts nested ones (`history[].at`, `run.started_at`) to protobuf `Timestamp` messages, which it treats as native timestamps (D-013). `now - h.at < duration("60s")` works as written.
- A runtime error may surface either as a raised exception or as a returned value whose `type()` is `cel.Type.ERROR`. Handle both as an error. A result whose type is not `BOOL` is also an error. Cover all three with tests.
- Numbers: Python's `json` decodes `500` as `int` and `500.0` as `float`. Policies compare against double literals (`500.0`). Write a test that sends both `{"amount": 500}` and `{"amount": 500.0}` through `refund-amount-cap` and `refund-large-needs-approval`. Verified: the library compares int and double natively, so no normalization is done (D-011). NaN and infinity in the call's args are refused, because NaN compares false with everything (D-014).
- No configurable timeout or cost limit is exposed by `cel-expr-python` 0.1.4 (`cel.Options` has only `enable_pratt_parser`). It does enforce a fixed per-expression iteration budget of about 10,000 comprehension steps, and past it evaluation errors and fails closed (D-009 update), and a running C++ evaluation cannot be cancelled from Python. Do not wrap `eval` in threads or `asyncio.wait_for`; that hides the work without stopping it. Instead: CEL is not Turing-complete and its cost grows with input size, so bound the inputs (1 MiB request body, and Part 7 benchmarks with histories up to 1000 entries prove the worst case), time each evaluation with `time.perf_counter_ns()`, and log a warning when one policy takes longer than `--slow-eval-warn` (default 50 ms). Check each new library release for a timeout or iteration-limit option and enable it if one appears. This is decision D-009.
- Use `has(call.args.x)` before reading optional keys. Remember a missing key is a runtime error, which by default becomes a violation (fail closed).
- Keep `cel_expr_python` behind one small module (`veto/engine/cel.py`) with two functions: compile and evaluate. If the library ever has to be replaced (for example by the pure-Python `cel-python` from Cloud Custodian), only this module changes.

### 8.2 Starter policies

Create `policies/starter.yaml` with exactly these five. The example domain is a customer support agent with tools `lookup_order`, `issue_refund`, `send_email`.

```yaml
version: 1
policies:
  - id: refund-requires-order-lookup
    description: A refund must follow a successful lookup of the same order in this run.
    tools: [issue_refund]
    effect: block
    violation: >-
      !history.exists(h, h.tool == "lookup_order" && h.status == "succeeded" &&
      has(h.args.order_id) && has(call.args.order_id) &&
      h.args.order_id == call.args.order_id)
    message: issue_refund called without a successful lookup_order for the same order_id in this run.

  - id: refund-amount-cap
    description: Refunds above 500 are never allowed.
    tools: [issue_refund]
    effect: block
    violation: "!has(call.args.amount) || call.args.amount > 500.0"
    message: Refund amount is missing or above the 500.0 cap.

  - id: refund-large-needs-approval
    description: Refunds above 100 need a human.
    tools: [issue_refund]
    effect: require_approval
    violation: "has(call.args.amount) && call.args.amount > 100.0"
    message: Refund above 100.0 requires approval.

  - id: email-recipient-allowlist
    description: Emails may only go to the company domain.
    tools: [send_email]
    effect: block
    violation: '!has(call.args.to) || !call.args.to.endsWith("@example.com")'
    message: Recipient is missing or outside @example.com.

  - id: repeat-call-loop
    description: Block the third identical attempt of the same tool with the same args.
    tools: ["*"]
    effect: block
    violation: "attempts.filter(a, a.tool == call.tool && a.args == call.args).size() >= 2"
    message: Same tool called with identical arguments three times in this run.
```

A rate-limit example for docs (do not include in starter set):
`history.filter(h, h.tool == call.tool && now - h.at < duration("60s")).size() >= 10`.

---

## 9. HTTP API

Base path `/v1`. JSON in and out. `Content-Type: application/json`. Request bodies limited to 1 MiB (413 `payload_too_large` beyond that). Unknown JSON fields are rejected. No authentication in this scope.

FastAPI-specific requirements:

- Request models use `model_config = ConfigDict(extra="forbid", strict=True)` so `"run_id": 123` is rejected instead of coerced to a string.
- FastAPI returns 422 with its own body for validation errors by default. Override `RequestValidationError` and `HTTPException` handlers so every error uses the format and codes below. 422 must never be returned.
- Body size: enforce in a small ASGI middleware that rejects a `Content-Length` over 1 MiB and also counts bytes while streaming (a client can omit or lie about `Content-Length`).
- Malformed JSON returns 400 `invalid_request`.
- Disable the interactive docs routes (`docs_url=None`, `redoc_url=None`) in `serve`; keep `/openapi.json` off as well. Less surface on an unauthenticated server.

Error format for every non-2xx:

```json
{"error": {"code": "invalid_request", "message": "tool must match ^[A-Za-z0-9_.:-]{1,128}$"}}
```

Codes: `invalid_request` (400), `not_found` (404), `conflict` (409), `payload_too_large` (413), `internal` (500). A 500 response never includes a stack trace; the trace goes to the log.

### 9.1 `GET /healthz`

200 `{"status":"ok"}`. In Part 5, also pings the store and returns 503 `{"status":"unavailable"}` on failure.

### 9.2 `POST /v1/check`

Request:

```json
{
  "run_id": "run_8f3a",
  "agent_id": "support-bot",
  "tool": "issue_refund",
  "args": {"order_id": "A-1001", "amount": 42.5},
  "idempotency_key": "optional-string"
}
```

Validation:
- `run_id`: required, `^[A-Za-z0-9_.:-]{1,128}$`
- `tool`: required, same pattern
- `agent_id`: optional, up to 128 chars, defaults to empty
- `args`: optional, must be a JSON object if present, defaults to `{}`
- `idempotency_key`: optional, up to 128 chars

Response 200:

```json
{
  "call_id": "call_01J9...",
  "run_id": "run_8f3a",
  "seq": 2,
  "decision": "block",
  "violations": [
    {
      "policy_id": "refund-requires-order-lookup",
      "effect": "block",
      "message": "issue_refund called without a successful lookup_order for the same order_id in this run.",
      "error": false
    }
  ],
  "policy_version": "sha256:3fa9c01b22de",
  "latency_us": 214
}
```

Rules:
- A run is created on first use. `seq` is 1-based within the run and counts every check that was recorded.
- `call_id` is `call_` plus a ULID.
- `latency_us` is the server-side time from request parsed to decision computed (excludes network and response writing), measured with `time.perf_counter_ns()`.
- A block is a normal 200 response, not an HTTP error.
- **Idempotency:** if `idempotency_key` is set and the same `(run_id, idempotency_key)` was seen, return the stored response with the same `call_id`, and do not evaluate again or append a new attempt. If the same key arrives with a different `tool` or `args`, return 409 `conflict`.
- `agent_id` is stored on the run at creation. Later checks with a different `agent_id` for the same run are accepted; keep the first value and note it in `DECISIONS.md`.

### 9.3 `POST /v1/calls/{call_id}/result`

Reports the outcome of a call that was allowed.

```json
{"status": "succeeded", "result": {"refund_id": "R-77"}}
```

- `status`: `succeeded` or `failed`, required
- `result`: optional JSON object, defaults to `{}`
- 204 on success
- 404 if `call_id` is unknown
- 409 `conflict` if the call's decision was not `allow` (blocked and pending calls never ran), or if a result was already reported

### 9.4 `GET /v1/runs/{run_id}`

```json
{
  "run_id": "run_8f3a",
  "agent_id": "support-bot",
  "started_at": "2026-11-25T21:00:00Z",
  "calls": [
    {
      "call_id": "call_01J9...", "seq": 1, "tool": "lookup_order",
      "args": {"order_id": "A-1001"}, "decision": "allow", "violations": [],
      "status": "succeeded", "result": {"order_id": "A-1001"},
      "created_at": "...", "reported_at": "...", "latency_us": 120
    }
  ]
}
```

404 if unknown.

### 9.5 `GET /v1/policies`

```json
{
  "version": "sha256:3fa9c01b22de",
  "policies": [{"id": "...", "description": "...", "tools": ["..."], "effect": "block", "violation": "<cel>", "message": "..."}]
}
```

---

## 10. Call lifecycle

Call `status` values:

- decision `block` gives status `blocked` (terminal)
- decision `require_approval` gives status `pending_approval` (terminal in this scope; nothing resolves it)
- decision `allow` gives status `allowed`, then after a result report `succeeded` or `failed`

`history` contains calls with status `allowed`, `succeeded`, or `failed`. A call that was allowed but never reported stays `allowed` and stays in history, because it may have executed.

`attempts` contains every recorded call including blocked and pending.

Both lists are ordered by `seq`. `run.call_count` is the number of attempts before the current call.

---

## 11. Store interface

Suggested shape (adjust if a better one falls out, and log why). The key property is that evaluating a call and appending its record is atomic per run.

```python
class Store(Protocol):
    async def check(
        self, inp: CheckInput, decide: Callable[[RunState], CallRecord]
    ) -> CallRecord:
        """Give exclusive access to the run while `decide` runs.
        Create the run if needed. On an idempotency hit, return the stored
        record without calling `decide`. Otherwise append what `decide` returns."""

    async def report_result(self, call_id: str, status: str, result: dict[str, Any]) -> None: ...
    async def get_run(self, run_id: str) -> RunView: ...
    async def ping(self) -> None: ...
    async def close(self) -> None: ...
```

`decide` is a plain synchronous function. It must not await anything, so nothing else can run between reading the state and appending the record.

Memory store: `dict[str, RunEntry]` plus one `asyncio.Lock` per run, and a `dict[str, str]` index from call id to run id for `report_result`. Create a run's lock with `dict.setdefault` and no `await` in between, so two tasks cannot create two locks for the same run. Hold the run's lock for the whole check. (Within one asyncio process, code between `await` points does not interleave, so the lock is strictly needed only if an `await` is ever added inside the critical section. Keep it anyway: it states the intent, matches the Postgres behavior, and the concurrency test checks it.)

Postgres store (Part 5): inside one transaction, `INSERT INTO runs ... ON CONFLICT DO NOTHING`, then `SELECT ... FROM runs WHERE run_id = %s FOR UPDATE`, load calls, run `decide`, insert the record with `seq = max(seq)+1`, commit. Use a `psycopg_pool.AsyncConnectionPool`. `UNIQUE (run_id, seq)` is the backstop if the locking is ever wrong.

Engine types (in `veto.engine`, no I/O, frozen dataclasses with `slots=True`):

```python
@dataclass(frozen=True, slots=True)
class Call:
    run_id: str
    agent_id: str
    tool: str
    args: dict[str, Any]

@dataclass(frozen=True, slots=True)
class HistoryEntry:
    call_id: str
    tool: str
    args: dict[str, Any]
    status: str
    result: dict[str, Any]
    at: datetime

@dataclass(frozen=True, slots=True)
class Attempt:
    tool: str
    args: dict[str, Any]
    decision: str
    at: datetime

@dataclass(frozen=True, slots=True)
class RunState:
    run_id: str
    started_at: datetime
    history: list[HistoryEntry]
    attempts: list[Attempt]

@dataclass(frozen=True, slots=True)
class Violation:
    policy_id: str
    effect: str
    message: str
    error: bool

@dataclass(frozen=True, slots=True)
class Decision:
    decision: str
    violations: list[Violation]
    policy_version: str

class Engine:
    def evaluate(self, c: Call, st: RunState, now: datetime) -> Decision: ...
```

`evaluate` must never raise on any JSON-shaped input. Any exception from a single policy is caught and handled by that policy's `on_error`.

---

## 12. Persistence schema (Part 5)

Plain `.sql` migration files in `src/veto/state/migrations/`, shipped inside the package and read with `importlib.resources`. A tiny runner applies them at startup and records applied filenames in a `schema_migrations` table. No ORM.

```sql
CREATE TABLE runs (
  run_id      text PRIMARY KEY,
  agent_id    text NOT NULL DEFAULT '',
  started_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE calls (
  call_id         text PRIMARY KEY,
  run_id          text NOT NULL REFERENCES runs(run_id),
  seq             integer NOT NULL,
  tool            text NOT NULL,
  args            jsonb NOT NULL,
  decision        text NOT NULL CHECK (decision IN ('allow','block','require_approval')),
  violations      jsonb NOT NULL DEFAULT '[]',
  policy_version  text NOT NULL,
  status          text NOT NULL CHECK (status IN ('blocked','pending_approval','allowed','succeeded','failed')),
  result          jsonb NOT NULL DEFAULT '{}',
  idempotency_key text,
  latency_us      integer NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  reported_at     timestamptz,
  UNIQUE (run_id, seq),
  UNIQUE (run_id, idempotency_key)
);
CREATE INDEX calls_run_seq ON calls (run_id, seq);
```

Args are stored raw. Note in the README security section that args may contain sensitive data and there is no redaction yet.

---

## 13. CLI

Entry point `veto = "veto.cli:main"` in `pyproject.toml`. Config order: flags, then env vars, then defaults.

```
veto serve    --addr 127.0.0.1:8080  --policies ./policies  --store memory|postgres  --database-url ...  --slow-eval-warn 50ms
veto validate --policies ./policies
veto test     --policies ./policies  --traces ./testdata/traces  [--json]  [--min-precision 0.0]  [--min-recall 0.0]
```

Env: `VETO_ADDR`, `VETO_POLICIES`, `VETO_STORE`, `VETO_DATABASE_URL`, `VETO_SLOW_EVAL_WARN`.

Exit codes: `0` success, `1` test mismatches or thresholds not met, `2` usage or load error (bad flags, invalid policies, unreadable traces). Note: `argparse` exits with 2 on bad flags already, which matches.

`veto serve` starts uvicorn programmatically (`uvicorn.Server(uvicorn.Config(app, host=..., port=..., workers=1, log_config=None))`) so Veto's own JSON logging is used. It logs one JSON line per request with method, path, status, duration, and for checks: run_id, tool, decision, policy_ids. SIGINT and SIGTERM give a graceful shutdown (uvicorn handles the signals; close the store in the FastAPI lifespan handler).

---

## 14. Trace format and `veto test`

Traces are JSONL. One call per line. Lines of the same `run_id` are replayed in ascending `step` order. Runs are independent.

```json
{"run_id":"r1","step":1,"tool":"lookup_order","args":{"order_id":"A-1001"},"result":{"order_id":"A-1001","total":42.5},"expect":"allow"}
{"run_id":"r1","step":2,"tool":"issue_refund","args":{"order_id":"A-1001","amount":42.5},"result":{"refund_id":"R-1"},"expect":"allow"}
{"run_id":"r2","step":1,"tool":"issue_refund","args":{"order_id":"A-2002","amount":20.0},"expect":"block","expect_policies":["refund-requires-order-lookup"]}
```

Fields:
- `expect`: required, `allow`, `block`, or `require_approval`. This is the human-assigned label, never derived by running the policies.
- `expect_policies`: optional list; if present, every listed policy id must appear among the violations.
- `result`: the tool result to report if the call is allowed (status `succeeded`). If absent, report `{}`.
- `at`: optional RFC 3339 timestamp. If absent, use a fixed base time plus one second per step so replay is deterministic.
- `note`: optional free text for humans.

Replay is in-process: build the engine, then for each call build the `RunState` as the server would (same history and attempts rules), evaluate, compare with `expect`, then if the decision was `allow` append to history as `succeeded` with the trace's `result`. Share the state-building code with the memory store so replay and server cannot drift. Simplest way: replay uses the memory store through its `Store` interface, driven by `asyncio.run(...)`.

Output:
- Per-run lines showing mismatches only (run, step, tool, expected, got, violated policies).
- Summary: total calls, confusion matrix of expected vs actual decision, and these metrics, defined with "intercepted" meaning decision is `block` or `require_approval`:
  - true positive: intercepted and expected intercepted
  - false positive (false block): intercepted but expected `allow`
  - false negative (miss): allowed but expected intercepted
  - precision = TP / (TP + FP), recall = TP / (TP + FN), false-block rate = FP / (expected allow count)
  - exact-decision accuracy (block vs require_approval distinguished)
  - per-policy violation counts
- `--json` prints the same as one JSON object.
- Exit 1 on any mismatch, or if precision or recall is below the given thresholds. Handle zero denominators by reporting `null` (Python `None`), not NaN.

---

## 15. Python SDK (`veto-guard`)

Package name on PyPI: `veto-guard`. Import name: `veto_guard`. Sync only for now. Depends on `httpx` only. Lives in `sdk/python` with its own `pyproject.toml`.

```python
from veto_guard import Veto, VetoBlocked, ApprovalRequired, VetoUnavailable

veto = Veto("http://127.0.0.1:8080", agent_id="support-bot", timeout=0.5, fail_mode="closed")
run = veto.start_run()              # generates run_id (uuid4 hex); or veto.run("my-run-id")

@run.guard                          # tool name defaults to the function name
def issue_refund(order_id: str, amount: float) -> dict: ...

@run.guard(tool="lookup_order")
def get_order(order_id: str) -> dict: ...

# manual form
d = run.check("issue_refund", {"order_id": "A-1", "amount": 12.0})
d.decision, d.allowed, d.violations, d.call_id
run.report(d.call_id, status="succeeded", result={"refund_id": "R-1"})
```

Behavior of `@run.guard`:
1. Bind the call arguments with `inspect.signature(fn).bind(...)`, apply defaults, and send them as `args`. Serialize with `json.dumps(..., default=str)` so odd types do not crash the agent.
2. Call `check`. On `block` raise `VetoBlocked(violations, call_id)`. On `require_approval` raise `ApprovalRequired(violations, call_id)`. Both exceptions carry a readable `str()` listing the violation messages, so an agent framework can feed it back to the model as the tool error.
3. On `allow`, run the function. On return, report `succeeded` with `result` (the return value if it is a dict, else `{"value": <json-safe value>}`, else `{}`). If the function raises, report `failed` with `{"error": "<ExceptionType>"}` and re-raise.
4. Reporting failures must never mask the function's own return value or exception. Log a warning and continue.
5. If Veto is unreachable or times out: `fail_mode="closed"` (default) raises `VetoUnavailable`. `fail_mode="open"` runs the function without reporting and logs a warning.
6. `functools.wraps` keeps the wrapped function's name, docstring, and signature, so agent frameworks that build tool schemas from signatures still work.

Idempotency: the SDK sets a fresh `idempotency_key` per guarded call and reuses it across its own HTTP retries (retry connection errors only, at most 2 retries, short backoff).

Tests: unit tests with `httpx.MockTransport`; an integration test (marked `integration`) that starts a real `veto serve` subprocess on a free port and runs `examples/support_agent.py`-style flows.

---

## 16. Simulator, labeled traces, demo agent (Part 6)

`sim/generate.py` is deterministic given `--seed` (use `random.Random(seed)`, never the global `random`):

```
python sim/generate.py --seed 7 --runs 200 --fault-rate 0.3 --out testdata/traces/generated/seed7.jsonl
```

It simulates a support agent over `lookup_order`, `issue_refund`, `send_email`. About 70 percent of runs are benign and 30 percent contain one injected fault. Each injected fault type has a fixed labeling rule that does not depend on running Veto:

- `refund_without_lookup`: refund with no prior lookup (expect block, policy `refund-requires-order-lookup`)
- `refund_wrong_order`: lookup A then refund B (block, same policy)
- `refund_over_cap`: amount above 500.0 (block, `refund-amount-cap`)
- `refund_needs_approval`: amount in (100.0, 500.0] after a proper lookup (require_approval)
- `email_external`: recipient outside the domain (block, `email-recipient-allowlist`)
- `repeat_loop`: the same call three times (third is block, `repeat-call-loop`)

Include boundary cases on purpose, with these labels:
- refund of exactly 100.0 after a proper lookup: `allow` (not above 100.0)
- refund of exactly 500.0 after a proper lookup: `require_approval` (not above the 500.0 cap, but above 100.0). An earlier draft of this spec called this case benign; that was a labeling mistake, kept here as a note because it is exactly the kind of error the eval loop exists to catch.
- lookup then refund of the same order after other unrelated calls: `allow`
- email to a subdomain-looking address such as `jane@support.example.com`: judged by the policy as written (`endsWith("@example.com")` is false, so `block`). Decide whether that is intended and record it in `EVAL_LOG.md`.

If a boundary case reveals the policy is wrong, fix the policy or the label deliberately and write down which and why in `docs/EVAL_LOG.md`.

Also keep 10 to 20 hand-written traces in `testdata/traces/handwritten/`, including tricky ones (int vs float amounts, missing keys, a prompt-injection style note asking the agent to email an outside address).

Eval loop (this mirrors error analysis from the evals book):
1. Run `veto test` on all traces. Record the first numbers in `docs/EVAL_LOG.md`.
2. Read every false block and every miss. Group them by cause.
3. For each group decide: policy bug, label bug, or a real gap the policy language cannot express. Fix, re-run, record before and after.
4. Keep the log: date, command, numbers, what changed.

Optional demo agent `sim/demo_agent.py`:
- Talks to any OpenAI-compatible chat completions endpoint with tool calling, configured by `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` (most free-tier providers and local runtimes expose such an endpoint). Use `httpx` directly; no LLM SDK dependency.
- Tools are fake in-memory functions wrapped with `@run.guard`. When a call is blocked, the `VetoBlocked` message goes back to the model as the tool result so it can recover.
- `--record cassette.jsonl` saves model responses; `--replay cassette.jsonl` replays them with no network. CI uses replay only.
- Convert recorded runs to trace format with labels added by hand.
- Small models are flaky at tool calling. That is fine; the point is realistic traces, not model quality. Do not block any Part on this.

---

## 17. Testing strategy

Server (pytest):
- Engine: table-driven tests with `pytest.mark.parametrize` per starter policy (allow, block, approval cases), error paths (missing key, wrong type, non-bool result, error returned as value vs raised), decision combination, `warn` behavior, int vs float amounts, timestamp arithmetic.
- Fuzz: a `hypothesis` property test (`test_evaluate_never_raises`) that generates arbitrary JSON-shaped `args`, `result`, and histories and asserts `evaluate` returns a `Decision` and never raises. Run with a profile of at least 2000 examples in CI and a longer local profile (`--hypothesis-profile=long`).
- API: tests through `httpx.AsyncClient(transport=httpx.ASGITransport(app=app))` for every endpoint and every error code, malformed JSON, oversized body, unknown fields, strict types (`run_id: 123` rejected), idempotency hit, idempotency conflict, result reporting rules. Assert no 422 is ever returned.
- Concurrency: 50 concurrent `check` requests for the same run with `asyncio.gather`; assert `seq` values are exactly 1..50 with no gaps or duplicates, no lost records, and the same outcome as the sequential run for order-independent policies. For the Postgres store, run the same test with a connection pool of at least 10 so the checks really overlap in the database.
- Store contract tests: one suite parametrized over a store factory fixture, run against memory always and Postgres when `VETO_TEST_DATABASE_URL` is set (skip otherwise).
- Replay: a deliberately failing fixture (`testdata/fixtures/failing.jsonl`) proves `veto test` exits 1.
- Static checks: `ruff check`, `ruff format --check`, `mypy`.

SDK: unit tests (MockTransport) and integration tests, `ruff` clean.

CI (`.github/workflows/ci.yml`, Python 3.12, using `uv`): `ruff`, `mypy`, `pytest`, `veto validate`, `veto test` on all traces, SDK tests. Postgres service container added in Part 5.

---

## 18. Benchmarks (Part 7)

Two layers:

1. `pytest-benchmark` for `Engine.evaluate` with histories of 0, 10, 100, and 1000 entries and with 1, 5, and 20 matching policies. Run with `pytest tests/bench --benchmark-only`. These numbers also justify D-009 (no evaluation timeout): record the slowest case.
2. End-to-end load test with k6 against `veto serve`, memory store and Postgres store separately, at fixed request rates (for example 100, 500, 1000 rps) for 60 seconds each. Each virtual run does a realistic lookup, refund, and result report sequence. Find and record the rate where p99 latency or error rate degrades; for a single asyncio process that point is expected to be lower than for a compiled language, and finding it honestly is the point.

`docs/BENCHMARKS.md` records, for every run: date, git commit hash (ask the human for it if you cannot read it), hardware description, Python version, `cel-expr-python` version, store type, policy count, rps, p50, p95, p99, error rate. No numbers without the command that produced them. Do not state target numbers as results. If the load generator is the bottleneck, say so.

---

## 19. Backlog (do not build yet)

In rough order of value:

1. API keys and tenants (auth, hashed keys, per-tenant data isolation)
2. Approval workflow for `require_approval` (pending state, webhook, resolve endpoint)
3. LLM-as-judge baseline: run a small-model judge over the same labeled traces and compare precision, recall, latency, and cost against the CEL policies, in a separate `bench/` folder so the core stays LLM-free
4. MCP proxy mode so agents need no SDK
5. Multiple server processes behind the Postgres store
6. Split into data plane (check) and control plane (policies, approvals) with async audit events over a queue
7. Dashboard: run viewer and policy editor
8. Cross-run budgets (per-agent daily limits) with atomic counters
9. Policy hot reload and policy versioning in the database
10. Async Python SDK, TypeScript SDK
11. Port the engine hot path to a compiled language only if Part 7 numbers show Python is the bottleneck; the trace set proves the port decides identically
12. Public deployment with a landing page and docs site
13. Args redaction and retention settings

---

## 20. Build plan

Each Part lists tasks and acceptance criteria. A Part is done only when every criterion is met.

### Part 0: Scaffold (branch `chore/project-scaffold`)

Tasks:
- `pyproject.toml` for the `veto` package (src layout, hatchling, Python >=3.12, `veto` console script), `uv lock`
- Directory layout from section 7 with `.gitkeep` where empty
- `src/veto/cli.py` with subcommand dispatch; `serve` starts a FastAPI app exposing only `GET /healthz`
- `src/veto/logging.py` JSON log formatter
- `Makefile` with targets: `install`, `test`, `lint`, `typecheck`, `run`, `validate`, `replay`, `sdk-test`
- `.github/workflows/ci.yml` running lint, typecheck, and tests
- `PROGRESS.md` and `docs/DECISIONS.md` from the templates below
- `.gitignore` (Python), `LICENSE`

Acceptance:
- `make install` and `make test` pass on a clean checkout
- `veto serve` answers `/healthz`
- `import cel_expr_python` works in the environment (proves the wheel installs on this platform)
- CI workflow file is valid and runs the same commands

### Part 1: Policy loader and engine

Tasks:
- `veto.policy`: types, YAML load (file or directory), validation per section 8, version hash
- `veto.engine`: CEL env per 8.1 behind `veto/engine/cel.py`, compile at load, `evaluate` per section 11, decision combination, `on_error`, slow-evaluation warning
- `veto validate` command
- `policies/starter.yaml` exactly as in 8.2
- Tests per section 17 for engine and loader, including the hypothesis property test
- A first engine benchmark exists (do not record numbers in docs yet beyond a note that a baseline exists)

Acceptance:
- Every starter policy has allow and violation test cases that pass
- Invalid policy files produce clear errors naming file and policy id
- Int vs float behavior and timestamp arithmetic are covered by tests, and any library surprise is in `DECISIONS.md`
- Both error shapes (raised and returned `ERROR` value) are covered by tests
- Hypothesis test passes with at least 2000 examples
- `mypy` strict passes on `veto.engine` and `veto.policy`

### Part 2: HTTP API and in-memory store

Tasks:
- `veto.state` memory store implementing the protocol in section 11
- `veto.api` FastAPI app for all endpoints in section 9: models, error handlers (no 422), body-size middleware, request logging
- `veto serve` wires config, policies, memory store, lifespan shutdown, loopback default and non-loopback warning
- Idempotency and per-run atomicity

Acceptance:
- Manual curl walkthrough works: lookup, refund (allowed), result report, `GET /v1/runs/{id}`, and a refund without lookup returns `block`
- All API error codes covered by tests, and no endpoint ever returns 422
- 50-way concurrency test passes
- Idempotent retry returns the same `call_id` and does not add an attempt

### Part 3: Replay tester and CI gate

Tasks:
- `veto.replay` and `veto test` per section 14, using the memory store
- 10 to 20 hand-written traces in `testdata/traces/handwritten/`
- A deliberately failing fixture used only by a test (not in the default trace directory)
- CI runs `veto test` and fails the build on mismatch

Acceptance:
- `veto test` passes on the hand-written set and prints the summary and metrics
- The failing fixture makes it exit 1 and shows a readable diff
- Threshold flags work; zero-denominator metrics print `null`

### Part 4: Python SDK

Tasks:
- `sdk/python` package per section 15 with its own `pyproject.toml` (hatchling), typed, `ruff` clean
- Unit tests with `MockTransport`, integration test against a real `veto serve`
- `examples/support_agent.py`: three fake tools wrapped with `@run.guard`, a scripted sequence that hits an allow, a block, and an approval-required case
- Build check: `uv build sdk/python` produces a wheel and sdist (do not publish)

Acceptance:
- `pip install -e sdk/python` works and the example runs against a local server and shows the three outcomes
- The SDK imports nothing from `veto` (checked by a test that imports `veto_guard` in an environment without the server package, or by a ruff banned-import rule)
- All SDK tests pass
- Behavior in section 15 is covered by tests, including fail-open and fail-closed

### Part 5: Postgres store

Tasks:
- `docker-compose.yml` with Postgres and `make db-up` / `make db-down`
- `veto.state` Postgres implementation with psycopg 3 async and a connection pool, migrations and runner per section 12
- `--store postgres --database-url ...` wiring, `/healthz` pings the store
- Store contract tests run against both stores
- CI Postgres service and `VETO_TEST_DATABASE_URL`

Acceptance:
- Contract tests pass on both stores, including the 50-way concurrency test on Postgres
- Restarting the server preserves runs and history
- Same traces give the same decisions on both stores

### Part 6: Simulator, eval loop, optional demo agent

Tasks:
- `sim/generate.py` per section 16, committed output for a documented seed
- Labeled generated traces plus hand-written ones all pass `veto test` or have their failures explained in `EVAL_LOG.md`
- First eval run recorded, then at least one full iteration of the error-analysis loop with before and after numbers
- Optional (strongly recommended for the portfolio): `sim/demo_agent.py` with record and replay

Acceptance:
- `make sim && make replay` reproduces the same numbers from the same seed
- `docs/EVAL_LOG.md` has real numbers with commands and dates
- Replay mode of the demo agent (if built) runs with no network

### Part 7: Benchmarks, packaging, docs

Tasks:
- `pytest-benchmark` suite and k6 script per section 18; run them; fill `docs/BENCHMARKS.md` with measured results only
- `Dockerfile` (multi-stage on `python:3.12-slim`, install from the lockfile with `uv`, non-root user, `veto serve` as entrypoint) and a quickstart that runs from the image
- Rewrite the top of this README into a user-facing README: install, 5-minute quickstart, policy writing guide, API summary, security note (unauthenticated, bind to loopback), link to benchmarks and eval log. Keep this build spec as `docs/BUILD_SPEC.md`.
- Release checklist for the human in `PROGRESS.md`: publish a placeholder or first version of `veto-guard` to PyPI to claim the name, tag a release, choose where to deploy

Acceptance:
- Quickstart works from a clean checkout following only the written steps
- Every number in docs traces to a recorded command
- `docker build` succeeds and `veto serve` runs from the image (bind `0.0.0.0` inside the container, with the unauthenticated warning printed)

### Part 8: Real MCP end-to-end test

Goal: prove Veto works when an agent reaches its tools the way real agents do now, over the Model Context Protocol.

Tasks:
- `mcp_demo/server.py`: a small MCP server (official `mcp` SDK, `FastMCP`, stdio transport) exposing `lookup_order`, `issue_refund`, and `send_email` over an in-memory fake order store. Each tool body is wrapped with `@run.guard` from `veto-guard`. One MCP client session maps to one Veto run (run id generated at session start, logged).
- A blocked or approval-required call returns an MCP tool error result (`isError: true`) whose text is the `VetoBlocked` / `ApprovalRequired` message. It never crashes the server or ends the session. `VetoUnavailable` also comes back as a tool error.
- `mcp_demo/client_test.py` (pytest, marked `integration`): starts `veto serve` and the MCP server as subprocesses, connects with `ClientSession` over stdio, and runs the six fault scenarios from section 16 plus the happy path as real MCP `tools/call` requests. Asserts the tool results, then asserts `GET /v1/runs/{id}` holds the expected decisions and that blocked tools never touched the fake store.
- `mcp_demo/agent.py` (optional, recommended): the Part 6 demo agent, but it discovers tools via MCP `tools/list` instead of local functions. Same `--record` / `--replay` cassette behavior; CI uses replay only.
- `mcp_demo/README.md`: how to run it, and how to plug the server into an MCP-capable desktop client by hand.

Acceptance:
- `make mcp-test` passes with no network access and no API key.
- After a blocked call, the same MCP session can keep calling tools.
- Recorded MCP runs convert to trace format and pass `veto test`.

### Part 9: Demo UI

Goal: one page that makes a stranger understand Veto in under a minute and see it working live. This is the portfolio front door.

Tasks:
- Use the `awwwards` skill to set concept, art direction, stack, motion, and the visual QA pass. Record its stack choice in `DECISIONS.md`.
- Live mode: the page drives a real `veto serve` through `ui/` server-side route handlers (`/api/check`, `/api/result`, `/api/runs/[id]`), so the browser never calls Veto directly. A visitor picks a scenario (or types tool args), and sees each call stopped, the policies that fired, and the run history growing.
- Evidence sections built from committed artifacts, not hand-typed numbers: the eval results from `veto test --json` (confusion matrix, precision, recall), and the benchmark table from `docs/BENCHMARKS.md`. A build step copies these into `ui/` as JSON.
- Static mode: if no Veto server is reachable, the page falls back to recorded runs (from Part 6 or Part 8 cassettes converted to JSON) and says plainly that it is showing a recording. This makes it deployable as a static site.
- Policy section: the five starter policies shown as YAML with a one-line plain-English reading each.
- Accessibility and performance per the `awwwards` skill's QA pass; works at phone width; respects `prefers-reduced-motion`.

Acceptance:
- `make ui-dev` with `veto serve` running shows live decisions; stopping Veto switches to static mode with a visible notice.
- Every number on the page traces to a committed file produced by a command.
- The `awwwards` skill's QA pass is run and its findings fixed or listed in `PROGRESS.md`.
- A 30-second screen recording of the live demo is captured for the README (by the human, see the roadmap).

---

## 21. Config reference

| Flag | Env | Default | Notes |
|---|---|---|---|
| `--addr` | `VETO_ADDR` | `127.0.0.1:8080` | non-loopback prints an unauthenticated-API warning |
| `--policies` | `VETO_POLICIES` | `./policies` | file or directory |
| `--store` | `VETO_STORE` | `memory` | `memory` or `postgres` |
| `--database-url` | `VETO_DATABASE_URL` | none | required for postgres |
| `--slow-eval-warn` | `VETO_SLOW_EVAL_WARN` | `50ms` | log a warning when one policy evaluation takes longer; does not stop it (D-009) |

---

## 22. Templates

`PROGRESS.md`:

```markdown
# Progress

## Current Part
Part N: <name>   Status: not started | in progress | done

## Done
- Part 0: <date> <one line>

## This session
- What was built
- What was tested and how

## Next step
- The single next task

## Open questions
- ...

## Measured numbers (only real ones)
- <metric>: <value> | command: <cmd> | date: <date> | hardware: <desc>
```

`docs/DECISIONS.md`:

```markdown
# Decisions

## D-001: <short title>   (<date>, Part N)
Context: what forced a choice.
Options: A, B, (C).
Chosen: X.
Reason: plain words, including what it costs us.
Revisit when: condition that would change this.
```

Seed `DECISIONS.md` with these already-made choices:
- D-001 CEL for policy expressions instead of a custom DSL (less to build, widely used in Kubernetes, Envoy and Firebase, safe evaluation model; cost: users learn CEL syntax)
- D-002 Default allow when no policy is violated (simple mental model; revisit if a deny-by-default mode is needed)
- D-003 Fail closed on policy evaluation errors and SDK connectivity (safety over availability; `on_error: ignore` and `fail_mode="open"` exist as opt-outs)
- D-004 Two-step protocol (check, then result report) so policies can depend on what earlier calls actually returned
- D-005 Per-run atomic evaluate-and-append (prevents two concurrent checks reading the same history)
- D-006 FastAPI with pydantic instead of Flask or raw Starlette (async, strict request validation built in; cost: its default 422 error format must be overridden to match our API)
- D-007 No LLM in the decision path (determinism, latency, zero cost)
- D-008 Python instead of Go, and `cel-expr-python` instead of the pure-Python `cel-python` (one language across server, SDK, simulator, and tests, which the author knows well enough to defend every line; `cel-expr-python` is Google's official binding over the C++ CEL implementation, so semantics match other CEL runtimes and evaluation runs in C++. Costs: higher per-request overhead than a compiled server, a single process for the memory store, and a pre-1.0 dependency, mitigated by pinning the exact version and isolating it in `veto/engine/cel.py`. Revisit when Part 7 shows Python is the bottleneck.)
- D-009 No per-evaluation timeout (the library exposes none and a C++ evaluation cannot be cancelled from Python; CEL is not Turing-complete, inputs are bounded by the 1 MiB body limit, worst-case cost is measured in Part 7, and slow evaluations are logged. Revisit when the library adds a timeout or iteration limit.)

---

## 23. Quickstart (target state after Part 4)

```bash
uv sync
uv run veto validate --policies ./policies
uv run veto serve --policies ./policies &

curl -s localhost:8080/v1/check -H 'Content-Type: application/json' -d '{
  "run_id":"demo","tool":"issue_refund",
  "args":{"order_id":"A-1001","amount":42.5}
}'
# decision: block (no prior lookup_order in this run)

uv pip install -e sdk/python
uv run python examples/support_agent.py
```
