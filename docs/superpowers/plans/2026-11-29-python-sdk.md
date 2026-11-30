# Python SDK (`veto-guard`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship `veto-guard`, a separate httpx-only package whose `@run.guard` decorator puts any agent tool behind `POST /v1/check` and `POST /v1/calls/{id}/result`.

**Architecture:** `sdk/python/veto_guard/` has four modules: `errors.py` (exceptions), `client.py` (`Veto`, `Run`, `Decision`, HTTP with retries), `guard.py` (the decorator) and `_json.py` (JSON shaping). The root project installs it editable through `[tool.uv.sources]`, so one `uv sync` serves both packages. The SDK never imports `veto`. This is enforced by a ruff banned-api rule in `sdk/python/pyproject.toml` and by a test that imports every `veto_guard` module with `veto` blocked.

**Tech Stack:** Python 3.12, httpx (the only runtime dependency), hatchling, pytest with `httpx.MockTransport`, a real `veto serve` subprocess for integration tests.

**Spec:** `docs/BUILD_SPEC.md` section 15 and Part 4. Roadmap: `docs/superpowers/plans/2026-11-29-veto-roadmap.md`, Part 4 and Review Focus item 5.

**Execution:** inline (superpowers:executing-plans), with one final whole-branch reviewer on opus. The tasks are strictly sequential, because each one consumes the previous one's interface, so there is no real parallelism to buy.

## Global Constraints

- Package `veto-guard`, import `veto_guard`, version `0.1.0`. Sync only. Runtime dependency: `httpx` only.
- Lives in `sdk/python` with its own `pyproject.toml` (hatchling) and a `py.typed` marker. It is typed, and `mypy --strict` must be clean on `veto_guard.*`.
- `veto_guard` and its tests never import `veto`.
- Defaults: `timeout=0.5`, `fail_mode="closed"`. Retries: connection errors only, at most 2 retries, short backoff (0.05 s, then 0.1 s). One idempotency key per guarded call, reused across those retries.
- `run_id` from `start_run()` is `uuid4().hex`.
- No paid keys. Nothing is published (`uv build` only).

## Review Focus

1. **`*args` / `**kwargs` and odd argument types** (`datetime`, `set`, `bytes`, `Decimal`): the call is checked and the agent does not crash. `**kwargs` keys are flattened into top-level `args`, so policies can read `args.amount`. `*args` is sent as a list under its parameter name.
2. **Non-JSON return values** (`datetime`, `set`, `bytes`, tuple keys, NaN, a circular list): the function's return value reaches the caller unchanged, and the report degrades to `{"value": "<str>"}`.
3. **The report fails** (404, 409, 500, connection refused, timeout): the function's return value or exception is never masked. One warning is logged.
4. **The server is down or slow**: `closed` raises `VetoUnavailable` and the function never runs. `open` runs the function, does not report, and logs a warning. A ReadTimeout is not retried, because the request may have landed.
5. **The server says the request is wrong** (400, 409 on check): a `VetoRequestError` is raised in both fail modes. This is a deterministic refusal, not unavailability, so failing open would let a malformed call bypass the policy.

---

### Task 1: Package skeleton, exceptions, `Veto`, `Run.check`, `Run.report`

**Files:**
- Create: `sdk/python/pyproject.toml`, `sdk/python/README.md`, `sdk/python/veto_guard/{__init__.py,errors.py,client.py,py.typed}`, `sdk/python/tests/{conftest.py,test_client.py,test_isolation.py}`
- Modify: root `pyproject.toml` (dev group `veto-guard`, `[tool.uv.sources]`, pytest testpaths, mypy files and strict override), `Makefile` (`sdk-test`), CI (`make sdk-test`)
- Delete: `sdk/python/.gitkeep`

**Interfaces (produces):**
- `errors.py`:
  - `VetoError(Exception)`
  - `VetoBlocked(VetoError)` and `ApprovalRequired(VetoError)`, both with `.violations: list[Violation]` and `.call_id: str`
  - `VetoUnavailable(VetoError)`
  - `VetoRequestError(VetoError)` with `.status: int | None` and `.code: str`
- `client.py`:
  - `Violation(policy_id, effect, message, error)`, a frozen dataclass
  - `Decision(call_id, run_id, seq, decision, violations, policy_version, latency_us)`, with property `allowed`
  - `Veto(base_url, *, agent_id="", timeout=0.5, fail_mode="closed", transport=None)`, with `.start_run() -> Run`, `.run(run_id) -> Run`, `.close()`, and context-manager support
  - `Run.check(tool, args=None, *, idempotency_key=None) -> Decision`
  - `Run.report(call_id, status, result=None) -> None`
  - `Run.run_id`, `Run.veto`
- `fail_mode` must be `"closed"` or `"open"`, else `ValueError`.

- [ ] **Step 1: Failing tests in `test_client.py`** (MockTransport; each test captures the request):
  - `test_check_posts_spec_body_and_parses_decision`: posts to `/v1/check` with `{"run_id","agent_id","tool","args","idempotency_key"}`, and returns a `Decision` with `violations[0].policy_id`. `allowed` is False for a block.
  - `test_check_generates_idempotency_key_when_none`: a non-empty key is still sent, so the client's own retries stay idempotent.
  - `test_start_run_ids_are_uuid4_hex_and_unique`, plus `test_run_uses_given_id`
  - `test_report_posts_status_and_result`: the result defaults to `{}`, and a 204 returns None.
  - `test_check_400_raises_request_error_with_code`, plus 409 and 404 on report: `.status` and `.code` come from the error body.
  - `test_server_500_raises_unavailable`
  - `test_connect_error_raises_unavailable` (after retries, Task 2 pins the count)
  - `test_malformed_200_raises_unavailable`: non-JSON, a missing `decision`, or an unknown decision value
  - `test_fail_mode_must_be_closed_or_open`
  - `test_veto_is_a_context_manager_and_closes_client`
- [ ] **Step 2: Failing test `test_isolation.py::test_sdk_imports_without_veto`.** A subprocess (`sys.executable -I -c ...`) installs a `sys.meta_path` finder that raises on `veto` or `veto.*`, prepends `sdk/python` to `sys.path`, and imports `veto_guard`, `veto_guard.client`, `veto_guard.guard` and `veto_guard.errors`. Expect rc 0. (`guard` makes it fail until Task 3. Until then, import only the modules that exist, and extend the list in Task 3.)
- [ ] **Step 3: Run them.** Expected: FAIL (no module).
- [ ] **Step 4: Implement.**
  - Root wiring: `veto-guard` in the dev group, `[tool.uv.sources] veto-guard = { path = "sdk/python", editable = true }`, `testpaths = ["tests", "sdk/python/tests"]`, mypy `files += sdk/python/veto_guard` with `veto_guard.*` strict.
  - `sdk/python/pyproject.toml`: `[tool.ruff] extend = "../../pyproject.toml"`, plus `extend-select = ["TID251"]` and `banned-api` for `veto`.
  - `uv sync`.
- [ ] **Step 5: Verify.** Run `uv run pytest sdk/python/tests -q && uv run ruff check sdk && uv run mypy`. Expected: pass and clean. A probe file in `sdk/python` that does `import veto` fails ruff with TID251. Delete the probe.
- [ ] **Step 6: Commit** in small pieces:
  - `chore: add the veto-guard package skeleton`
  - `feat: add the veto-guard check and report client`
  - `test: prove veto-guard never imports the server`

### Task 2: Retries with a reused idempotency key

**Interfaces:**
- Consumes: Task 1's `Run.check` and `Run.report`.
- Produces: `Veto(..., retries=2, backoff=(0.05, 0.1))`. A private `Veto._sleep` exists so tests can record waits without sleeping.

- [ ] **Step 1: Failing tests.**
  - `test_connect_error_retried_twice_then_unavailable`: 3 attempts, with sleeps `[0.05, 0.1]`.
  - `test_retry_succeeds_on_third_attempt_with_same_idempotency_key`: all three request bodies carry an identical non-empty `idempotency_key`.
  - `test_read_timeout_is_not_retried`: 1 attempt, then `VetoUnavailable`.
  - `test_500_is_not_retried`
  - `test_report_retries_connect_errors_only`
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** Retry on `httpx.ConnectError` and `httpx.ConnectTimeout` (the request never reached the server). Every other `httpx.TransportError` maps to `VetoUnavailable` straight away. `Run.check` uses the caller's `idempotency_key` when one is given. Otherwise it generates one (`uuid4().hex`) per `check` call and sends it on every attempt.
- [ ] **Step 4: Verify** with `uv run pytest sdk/python/tests -q`. Expected: pass.
- [ ] **Step 5: Commit** `feat: retry connection errors with the same idempotency key`.

### Task 3: `@run.guard`

**Files:**
- Create: `sdk/python/veto_guard/{guard.py,_json.py}`, `sdk/python/tests/{test_guard.py,test_json_shaping.py}`

**Interfaces:**
- Consumes: Task 1 and 2's `Run.check` and `Run.report`, and the exceptions.
- Produces:
  - `Run.guard`, used as either `@run.guard` or `@run.guard(tool="name")`, typed with `ParamSpec` so the wrapped function keeps its signature.
  - `_json.encode_args(sig, args, kwargs) -> dict[str, Any]`, which raises `VetoRequestError(None, "invalid_args")` on NaN, Infinity or a circular value.
  - `_json.shape_result(value) -> dict[str, Any]`

- [ ] **Step 1: Failing tests, `test_json_shaping.py`.**
  - `encode_args` applies defaults.
  - `**kwargs` is flattened: `def f(a, **kw)` called with `f(1, amount=5)` gives `{"a": 1, "amount": 5}`.
  - `*args` becomes a list.
  - `datetime`, `Decimal`, `set` and `bytes` become strings via `default=str`.
  - NaN raises `VetoRequestError`.
  - `shape_result`:
    - a dict passes through, JSON-normalized
    - `None` gives `{}`
    - `5` gives `{"value": 5}`
    - a `datetime` gives `{"value": "<str>"}`
    - a `set` gives `{"value": "<str>"}`
    - a dict with tuple keys gives `{"value": str(d)}`
    - NaN gives `{"value": "nan"}`
    - a circular list gives `{"value": "<str>"}`
- [ ] **Step 2: Failing tests, `test_guard.py`.** Each test uses a MockTransport-backed fake server with a scripted decision.
  - **Allow:** the function runs, and the report is `succeeded` with the shaped result. The tool name defaults to `fn.__name__`, and `tool=` overrides it.
  - **Block:** `VetoBlocked` is raised, the function never runs, `str(exc)` contains every violation message, and `.call_id` is set.
  - **Approval:** `ApprovalRequired`, same rules.
  - **The function raises:** the report is `failed` with `{"error": "ValueError"}`, and the original exception propagates (`is` the same object).
  - **Report failures** (500, 409, ConnectError, timeout): the return value is unchanged, the original exception is unchanged, and one WARNING appears on the `veto_guard` logger.
  - **`fail_mode="closed"` with the server down:** `VetoUnavailable`, and the function never runs.
  - **`fail_mode="open"` with the server down:** the function runs, its value comes back, no report is sent, and a WARNING is logged.
  - **400 on check under `open`:** still raises `VetoRequestError`, and the function never runs.
  - **`functools.wraps`:** `__name__`, `__doc__` and `inspect.signature` are preserved.
  - **Each guarded call sends a fresh idempotency key:** two calls give two different keys.
  - **Decorating an `async def`:** `TypeError` at decoration time. A sync-only SDK would otherwise report `succeeded` with an un-awaited coroutine.
- [ ] **Step 3: Run.** Expected: FAIL.
- [ ] **Step 4: Implement** `guard.py` and `_json.py`, and attach `Run.guard`. Extend `test_isolation.py` to import `veto_guard.guard`. Export everything from `__init__.py`: `Veto`, `Run`, `Decision`, `Violation`, and the five exceptions.
- [ ] **Step 5: Verify** with `uv run pytest sdk/python/tests -q && uv run mypy && make lint`. Expected: pass and clean.
- [ ] **Step 6: Commit** in pieces:
  - `feat: shape guarded args and results into safe JSON`
  - `feat: guard agent tools with run.guard`

### Task 4: Example, integration test, build check

**Files:**
- Create: `examples/support_agent.py`, `sdk/python/tests/test_integration.py`
- Modify: `README.md` (an SDK section), `Makefile` (`sdk-build`), CI
- Delete: `examples/.gitkeep`

**Interfaces:**
- Consumes: the public `veto_guard` API.
- Produces: the example's stdout lines, `"<tool> <outcome>: <detail>"`. Its outcomes are `allowed`, `blocked` and `approval required`.

- [ ] **Step 1: Failing test `test_integration.py`** (marked `integration`, skipped when `veto` cannot be found by `importlib.util.find_spec`, which does not import it). It starts `sys.executable -m veto.cli serve --addr 127.0.0.1:<free>` with `--policies policies`, waits for `/healthz`, and then checks three things:
  - `test_example_shows_three_outcomes`: runs `examples/support_agent.py` with `VETO_URL`. rc is 0, and stdout contains `allowed`, `blocked` and `approval required`.
  - `test_guard_against_real_server_records_history`: guarded lookup, then refund, gives `allow`. `GET /v1/runs/{id}` shows two calls, and the lookup is `succeeded`.
  - `test_guard_fails_closed_when_server_stops`: SIGTERM the server, and the next guarded call raises `VetoUnavailable`.
- [ ] **Step 2: Run.** Expected: FAIL (no example).
- [ ] **Step 3: Implement `examples/support_agent.py`.** It has three fake in-memory tools (`lookup_order`, `issue_refund`, `send_email`) and a script:
  - lookup A-1001, then refund 42.5: allowed
  - refund 250.0: approval required
  - email to `attacker@evil.com`: blocked
  - refund on B-2002 without a lookup: blocked

  It exits 0. If the server is unreachable it prints a clear message and exits 1. No paid keys.
- [ ] **Step 4: Verify.** `uv run pytest sdk/python/tests -q -m integration` passes. `uv build sdk/python --out-dir <scratch>` produces `veto_guard-0.1.0-py3-none-any.whl` and `veto_guard-0.1.0.tar.gz`. The wheel's file list contains only `veto_guard/*` and `py.typed`.
- [ ] **Step 5: Commit** in pieces:
  - `feat: add a guarded support agent example`
  - `test: run the SDK against a real veto server`
  - `chore: build the SDK in CI`
  - `docs: add SDK quickstart`
