# Decisions

Each entry records a real choice between alternatives, why it was made, what it costs, and when to revisit it.

## D-001: CEL for policy expressions   (2026-11-29, planning)
Context: policies need a condition language that non-authors can read and that is safe to evaluate on every request.
Options: a custom DSL; Python expressions; Rego (OPA); CEL.
Chosen: CEL.
Reason: nothing to design or build, widely used (Kubernetes, Envoy, Firebase), not Turing-complete, no side effects, compiles once. Python expressions would need a sandbox. Rego is a heavier language and runtime. Cost: policy authors learn CEL syntax.
Revisit when: policies need something CEL cannot express, found through the eval loop.

## D-002: Default allow when no policy is violated   (2026-11-29, planning)
Context: a call that matches no violated policy needs a decision.
Options: default allow; default deny.
Chosen: default allow.
Reason: simple mental model. Policies list what is forbidden, so adding Veto to an agent does not break tools nobody wrote rules for. Cost: an unforeseen dangerous call passes until someone writes a policy.
Revisit when: a user needs deny-by-default for a high-risk tool set.

## D-003: Fail closed on evaluation errors and SDK connectivity   (2026-11-29, planning)
Context: a policy can error at runtime (missing key, wrong type), and the SDK can lose its connection to Veto.
Options: fail open; fail closed; per-policy and per-client choice.
Chosen: fail closed by default, with opt-outs (`on_error: ignore` per policy, `fail_mode="open"` in the SDK).
Reason: for refunds and emails, a wrongly blocked call costs less than a wrongly allowed one. Cost: a buggy policy or a Veto outage blocks the agent.
Revisit when: availability matters more than safety for a deployment.

## D-004: Two-step protocol, check then result report   (2026-11-29, planning)
Context: some policies depend on whether an earlier call actually succeeded.
Options: check only; check plus result report.
Chosen: check plus result report.
Reason: without the report, "a lookup happened" cannot be told apart from "a lookup succeeded". Cost: two HTTP calls per tool call, and allowed calls that never get reported stay in history as `allowed`.
Revisit when: an MCP proxy can observe results directly.

## D-005: Atomic evaluate-and-append per run   (2026-11-29, planning)
Context: two checks for the same run can arrive at once.
Options: no locking; global lock; per-run lock.
Chosen: per-run exclusive section around read, decide and append.
Reason: without it, two checks can read the same history and both pass a rule one of them should fail, and both get the same `seq`. A per-run lock keeps different runs independent. Cost: checks within one run are serialized.
Revisit when: a single run needs high parallel throughput.

## D-006: FastAPI with pydantic   (2026-11-29, planning)
Context: the HTTP layer needs strict request validation and async handlers.
Options: Flask; raw Starlette; FastAPI.
Chosen: FastAPI with pydantic v2.
Reason: async, strict validation (`extra="forbid"`, strict types) built in, widely known. Cost: its default 422 validation format must be overridden to match the spec's error format, and its docs routes must be turned off.
Revisit when: framework overhead shows up in benchmarks.

## D-007: No LLM in the decision path   (2026-11-29, planning)
Context: some guardrails ask a model whether a call is safe.
Options: deterministic rules; LLM judge; both.
Chosen: deterministic rules only.
Reason: the same input gives the same decision, so it is testable in CI, adds microseconds instead of seconds, and costs nothing per call. A model should not be the last line of defense against another model. Cost: rules only catch what someone thought to write down.
Revisit when: the LLM-judge baseline (backlog) shows a class of errors rules cannot catch.

## D-008: Python instead of Go, and cel-expr-python   (2026-11-29, planning)
Context: the first draft of the spec targeted Go. The author knows Python and has to defend every line.
Options: Go with cel-go; Python with the pure-Python `cel-python` (Cloud Custodian); Python with Google's `cel-expr-python`.
Chosen: Python with `cel-expr-python==0.1.4`.
Reason: one language across server, SDK, simulator and tests. `cel-expr-python` is Google's official binding over the C++ CEL implementation (released 2026-11-06), so semantics match other CEL runtimes and evaluation runs in C++. Cost: higher per-request overhead than a compiled server, a single process for the memory store, and a pre-1.0 dependency, mitigated by pinning the exact version and isolating it in `veto/engine/cel.py`.
Revisit when: benchmarks show Python is the bottleneck.

## D-009: No per-evaluation timeout   (2026-11-29, planning)
Context: the first draft had a 50 ms timeout per policy evaluation.
Options: thread or asyncio timeout around `eval`; no timeout with bounded inputs and logging.
Chosen: no timeout. Inputs are bounded by the 1 MiB body limit, the worst case is benchmarked, and any evaluation over `--slow-eval-warn` (50 ms) gets logged.
Reason: `cel-expr-python` 0.1.4 exposes no timeout or cost limit (`cel.Options` has only `enable_pratt_parser`), and a running C++ evaluation cannot be cancelled from Python, so a wrapper timeout would hide work without stopping it. CEL is not Turing-complete, and its cost grows with input size. Cost: one pathological policy can stall the event loop for its full duration.
Revisit when: the library adds a timeout or iteration limit.

## D-010: Exit status after SIGTERM follows uvicorn   (2026-11-29, project scaffold)
Context: `veto serve` must shut down gracefully on SIGINT and SIGTERM. uvicorn 0.55 completes the graceful shutdown and then re-raises the signal, so the process exits with status 143 (killed by SIGTERM) instead of 0.
Options: keep uvicorn's behavior; subclass `uvicorn.Server` to swallow the re-raise and exit 0.
Chosen: keep uvicorn's behavior.
Reason: shutdown is still graceful (in-flight requests finish, the lifespan shutdown runs), and re-raising the signal is the standard Unix convention that supervisors understand. Subclassing would depend on uvicorn internals. Cost: a supervisor that treats any non-zero exit as a crash would misreport a normal stop.
Revisit when: a deployment target needs exit status 0 on SIGTERM.
