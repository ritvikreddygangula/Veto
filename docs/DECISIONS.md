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
Revisit when: the library exposes a configurable timeout or cost limit.
Update (2026-11-29, policy engine): review found the library does enforce a fixed iteration budget per expression, about 10,000 comprehension steps (`INTERNAL: Iteration budget exceeded`). Past it, evaluation errors and the policy fails closed. In practice, a run with more than about 10,000 history entries makes every history-scanning policy violate. That is safe, but it means very long runs need a new run id. Pinned by `test_iteration_budget_fails_closed`.

## D-010: Exit status after SIGTERM follows uvicorn   (2026-11-29, project scaffold)
Context: `veto serve` must shut down gracefully on SIGINT and SIGTERM. uvicorn 0.55 completes the graceful shutdown and then re-raises the signal, so the process exits with status 143 (killed by SIGTERM) instead of 0.
Options: keep uvicorn's behavior; subclass `uvicorn.Server` to swallow the re-raise and exit 0.
Chosen: keep uvicorn's behavior.
Reason: shutdown is still graceful (in-flight requests finish, the lifespan shutdown runs), and re-raising the signal is the standard Unix convention that supervisors understand. Subclassing would depend on uvicorn internals. Cost: a supervisor that treats any non-zero exit as a crash would misreport a normal stop.
Revisit when: a deployment target needs exit status 0 on SIGTERM.

## D-011: No number normalization before CEL   (2026-11-29, policy engine)
Context: JSON decodes `500` as int and `500.0` as float, and policies compare against double literals such as `500.0`. The spec planned to convert ints to floats if needed.
Options: normalize every int to float; pass numbers through unchanged.
Chosen: pass them through.
Reason: cel-expr-python compares int and double natively. `500 > 500.0` is false and `501 > 500.0` is true, pinned by `test_int_and_double_compare_natively` and `test_int_and_float_amounts_decide_the_same`. Converting would lose precision on large ints for no gain. Cost: ints between 2^63 and 2^64-1 arrive as CEL `uint`, so arithmetic mixing them with ints fails, and that fails closed.
Revisit when: a policy needs integer arithmetic on very large values.

## D-012: Missing keys and type errors are values, not exceptions   (2026-11-29, policy engine)
Context: a policy can read a key that is not there, or compare a string with a number.
Options: rely on exceptions; check both raised exceptions and ERROR values.
Chosen: the adapter checks both. A raised exception, an `ERROR` value and a non-bool result all become `CelEvalError`, which the engine turns into a violation under `on_error: violate`.
Reason: cel-expr-python returns an `ERROR` value for a missing key (`NOT_FOUND`), a type mismatch and an out-of-range int, and raises for others, such as the iteration budget. Checking only one would miss the other. Cost: none beyond a type check per evaluation.
Revisit when: the library changes how it reports errors.

## D-013: Nested datetimes go to CEL as protobuf Timestamps   (2026-11-29, policy engine)
Context: `history[].at` and `run.started_at` are datetimes nested inside maps. cel-expr-python accepts a datetime only as a top-level variable and rejects one inside a map or list.
Options: send RFC 3339 strings, so policies write `timestamp(h.at)`; send protobuf `Timestamp` messages, which the library treats as native timestamps.
Chosen: protobuf `Timestamp`, adding `protobuf` as a runtime dependency.
Reason: policy authors write exactly what the spec shows (`now - h.at < duration("60s")`), with no adapter quirk to learn. Cost: one more dependency, and a conversion per history entry per check, which shows up in the history-size benchmark.
Revisit when: the library accepts nested datetimes directly.

## D-014: NaN and infinity are refused in call args   (2026-11-29, policy engine)
Context: Python's `json` accepts `NaN` and `Infinity`. NaN compares false with every number, so `call.args.amount > 500.0` lets a NaN refund through.
Options: let policies handle it (`!(amount <= 500.0)`); refuse non-finite numbers in the call being checked; refuse them everywhere.
Chosen: refuse them in the call being checked. The activation fails and every applicable policy fails closed.
Reason: policy authors should not need to know IEEE comparison rules to write a safe cap. Refusing them in history and results too would poison every later call in a run because of one odd tool result. Cost: a NaN inside a past result is still visible to policies. The API should also reject non-finite numbers at the request boundary (check-api branch).
Revisit when: a real tool needs to send non-finite numbers.

## D-015: Oversized ints in past calls are widened, not refused   (2026-11-29, policy engine)
Context: CEL ints are 64-bit. The library converts lists lazily, so one int outside int64 and uint64 anywhere in `history` or `attempts` made every policy that walks those lists error. One blocked call with `amount: 2**70`, or a tool result with a 2^64 tracking number, made every later call in the run fail closed.
Options: refuse them at the API boundary only; widen them to float when building the CEL input; leave them as they are.
Chosen: widen them to float, or to text if they are too large even for that, in history, attempts and run. The call being checked keeps its ints, so it still fails closed.
Reason: a guardrail that one bad value can lock up a whole run trains people to work around it. Widening loses precision only on numbers already beyond what CEL can represent. Cost: a policy comparing such a past value exactly may see a rounded float.
Revisit when: the API rejects out-of-range ints at the boundary, which would make this a second line of defense.

## D-016: Lone surrogates never reach the CEL engine   (2026-11-29, check API)
Context: Python's `json` accepts `"\ud800"`, a lone UTF-16 surrogate. cel-expr-python 0.1.4 segfaults when map equality meets such a string, as in `repeat-call-loop`'s `a.args == call.args`. A first call passed, and the second identical call killed the process. Found in review and reproduced (exit status -11).
Options: refuse them at the API only; also refuse or escape them in the adapter.
Chosen: both. The API refuses them with 400. The adapter refuses them in the call being checked (fail closed) and escapes them with backslashes in earlier calls, the same pattern as D-015.
Reason: a guardrail that one request can crash is a denial-of-service hole, and the adapter is the only code that talks to the engine, so it must not trust its callers. Cost: a scan of every string per check.
Revisit when: the library fixes the crash. Report it upstream (cel-expr/cel-python).

## D-017: The API refuses JSON that is valid but hostile   (2026-11-29, check API)
Context: review found bodies that were accepted and then made `GET /v1/runs/{id}` return 500 permanently: `1e400` (parses to infinity), lone surrogates (cannot be encoded in the response), and nesting from about 500 to 990 levels (overflows the store's recursive copy).
Options: fix each consumer; refuse at the boundary.
Chosen: refuse at the boundary with 400 `invalid_request`: non-finite numbers, ints outside int64 and uint64, lone surrogates, NUL characters (Postgres text and jsonb refuse them), nesting deeper than 64 levels, and duplicate object keys.
Reason: one check in one place, before anything is stored. Duplicate keys are refused because a proxy that reads the first `tool` and Veto reading the last would judge different calls. Cost: some unusual but legitimate payloads, such as deeply nested documents, are refused.
Revisit when: a real tool needs deeper nesting. Raise `MAX_DEPTH` in `veto/api/body.py`.

## D-018: A run keeps the first agent_id   (2026-11-29, check API)
Context: spec section 9.2 accepts later checks for the same run with a different `agent_id`.
Options: reject a different agent_id with 409; overwrite it; keep the first.
Chosen: keep the first value on the run, and accept the call.
Reason: the spec asks for it, and with no authentication any client can send any `agent_id`, so rejecting would add friction without adding security. Cost: policies read `call.agent_id`, which is the value the request claims, not the run's stored one, so a policy that trusts `call.agent_id` trusts the client.
Revisit when: authentication exists (backlog item 1). Then the agent id comes from the credential.

## D-019: Per-check cost grows with the run, and one large run can stall others   (2026-11-29, check API)
Context: every check converts the run's whole history and attempts into CEL values on the single event loop. Final review sent 12 checks of about 1 MB each to one run. Check latency grew from 0.28 s to 2.38 s, and a one-line check in a different run waited 2.44 s.
Options: cache the converted values per call record; cap the total stored size per run; keep it as is and observe.
Chosen for now: observe. Building the policy input is timed and logged when it exceeds `--slow-eval-warn`, so the cost is visible.
Reason: the spec says not to optimize before measuring. This is now measured, but fixing it changes the engine and store contract, which belongs with the benchmarks work. Cost: an unauthenticated client can slow every run by growing one run. Mitigations, in order: a conversion cache per call record, then a per-run size budget.
Revisit when: benchmarks and packaging (Part 7). This is the first item there.
Update (2026-11-30, benchmarks and packaging): measured, then fixed the biggest part.
- **Where the time went:** profiling `evaluate` at 1000 history entries showed that converting history and attempts to CEL values took over 80% of a check. Evaluating the policies took 0.3 to 0.4 ms. Building the CEL activation itself was negligible.
- **The fix**, in `veto/engine/cel.py`:
  - plain JSON args and results are scanned and passed through instead of rebuilt
  - values are dispatched on exact type before the slow ABC checks
  - timestamps are cached per instant
- **Result:** the median check is 1.8x to 2.1x faster for runs with 10 or more entries (`docs/BENCHMARKS.md`). A Hypothesis test pins the converted values equal to the original conversion for JSON-shaped input with datetimes, oversized ints and lone surrogates. Review also checked subclasses, tuples, non-dict mappings, non-str keys and self-referential containers by hand, and found no difference. Two behaviors differ, and only for in-process engine callers, because the API, the SDK and replay cap nesting at 64:
  - Nesting of about 1,000 levels now converts instead of failing closed.
  - A deep hostile value is re-scanned at each level, and was measured at 23x slower than before for one contrived 62-level value.
- **Still true:** cost grows linearly with the run, at about 5 µs per entry, and a long run still holds the event loop for its whole check. The next steps, unchanged, are a conversion cache per stored call record, then a per-run size budget.

## D-020: The SDK's fail modes and what counts as "unavailable"   (2026-11-29, Python SDK)
Context: section 15 says `fail_mode="open"` runs the tool when Veto is unreachable or times out, and is silent on server errors and refusals.
Options: treat every SDK error alike; split them by whether a retry could ever succeed.
Chosen: two families.
- `VetoUnavailable` covers connection errors, timeouts, 5xx and malformed or unknown answers. Here `fail_mode` decides: closed raises, open runs the tool unreported with a warning.
- `VetoRequestError` covers any 4xx, plus args the SDK refuses locally. It always raises.
Reason: a 4xx is deterministic. Failing open on it would let a malformed call skip the policy every time. Cost: under `open`, a buggy server that answers 200 with garbage runs the tool unchecked.
Revisit when: servers report health in a way the SDK can trust.

## D-021: The SDK mirrors the server's JSON rules instead of importing them   (2026-11-29, Python SDK)
Context: the server refuses NUL, lone surrogates, ints outside [-2**63, 2**64-1], nesting over 64 and bodies over 1 MiB (D-014 to D-017). `veto-guard` may not import `veto`.
Chosen: copy the limits into `veto_guard/_json.py`. Args that break them raise `VetoRequestError` before sending. Results that break them degrade to a clipped `{"value": str}` of at most 4096 characters, so the call still records as `succeeded`.
Reason: an unreported result leaves the call `allowed`, and policies that need a prior success would then block legitimate calls. Cost: two copies of the limits, which a real-server integration test keeps honest.
Revisit when: the limits change. Update both places.

## D-022: The Postgres store locks the run row, plus one in-process lock per run   (2026-11-30, Postgres store)
Context: spec section 11 asks for `SELECT ... FOR UPDATE` on the run inside one transaction. Review showed that checks queued behind a run held by another process each sat on a pooled connection, so checks on unrelated runs timed out.
Chosen: the row lock serializes processes. An `asyncio.Lock` per run, taken before a connection, means each process has at most one waiter per run. Timestamps come from the store clock, not SQL `now()`, so both stores record the same times.
Reason: correctness across processes comes from the database, and fairness across runs from the process. Removing the row lock fails both 50-way concurrency tests. Cost: a slow check on one run still delays later checks on that run (D-019).
Revisit when: running several server processes in production (backlog item 5).

## D-023: jsonb changes how some numbers come back   (2026-11-30, Postgres store)
Context: jsonb stores numbers as exact decimals. `-0.0` comes back as `0.0`, and floats of 1e16 or more come back as ints. Key order is not kept.
Chosen: keep jsonb, as the spec asks. Idempotent retries compare in SQL (`args = %s::jsonb`), so they agree with the memory store's `json_equal`. Decisions on every labeled trace match across stores (`tests/replay/test_store_parity.py`).
Reason: values are equal as JSON. Cost: in past calls CEL may see an int where the memory store gives a double, so a custom policy doing mixed arithmetic on huge floats could decide differently. `GET /v1/runs` shows `1234567890123456800` for `1.2345678901234568e18`.
Revisit when: a policy needs exact float identity. Then store args as `json` or as text next to the jsonb.

## D-024: How Veto's answers travel over MCP   (2026-12-03, MCP end-to-end)
Context: the spec asks for a `FastMCP` server whose blocked calls come back as `isError` results carrying the Veto message. The `mcp` SDK is now 2.x. `FastMCP` became `MCPServer`, and a tool exception the SDK does not know reaches the client only as `Error executing tool <name>`, with the text withheld.
Options: pin `mcp<2`; build on 2.x.
Chosen: build on `mcp>=2.3,<3`.
- A Veto exception becomes a returned `CallToolResult` with `isError: true` and Veto's message as its text. `_meta["veto-guard/outcome"]` says `blocked`, `approval required`, `unavailable` or `error`. Raising `ToolError` would also carry the text, but not the outcome. The first version of the demo agent had to guess an outage from the run's history, and review showed it guessed wrong when checks failed while reads still worked.
- Arguments outside a tool's schema are refused. The SDK would drop them silently, so a model that added `bcc` would believe it was sent.
- One stdio process is one session and one Veto run.
Reason: a guard that blocks without saying why leaves the agent unable to recover. Cost: a client that keeps one process across several chats shares one run between them, documented in `mcp_demo/README.md`.
Revisit when: serving MCP over HTTP, where one process holds many sessions and each needs its own run.

## D-025: The public page is static, and its demo is precomputed   (2026-12-04, product page)
Context: the spec's Part 9 has a page that drives a live `veto serve`, with recordings as a fallback. The human asked for a product page on a public link. Veto has no login, stores arguments as sent, and one client can slow every run (D-019).
Options: host a Veto server behind the page; run CEL in the browser; precompute the engine's answers.
Chosen: precompute. A visitor has six calls to choose from. With the starter policies, a decision depends only on how often each call was made before, capped at two, so 3^6 = 729 states cover every sequence. `ui/scripts/build_data.py` asks the real engine for all of them, and the page looks them up.
- `tests/test_ui_data.py` replays 300 random sequences through the engine and compares. It also fails when the committed data is stale.
- The site is built with Astro (static HTML, about 33 KB of script, compressed) and published on GitHub Pages from `main`. It needs no account or secret and makes no third-party requests.
Reason: nothing public can be attacked or overloaded, and the demo cannot disagree with the engine. Cost: visitors cannot type their own arguments or rules. A new starter policy that depends on the order of calls would break the 729-state claim, and the random-sequence test would say so.
Revisit when: Veto has authentication and rate limits. Then a live mode is possible.

## D-026: The page is hosted on Cloudflare at its own domain   (2026-12-06, product page)
Context: the human asked for the page at `veto.ritvikreddy.dev`, on Cloudflare, where the domain lives. D-025 had it on GitHub Pages under `/Veto/`.
Options: Cloudflare builds from the repo (its Git integration); GitHub Actions builds, tests and deploys with `wrangler-action`.
Chosen: GitHub Actions. The page is served by a Worker with static assets only (`ui/wrangler.jsonc`), no Worker code, at the custom domain and nowhere else (`workers_dev: false`).
- Pull requests build and test as before. On `main`, the deploy job downloads the exact files the build tested and uploads them; it never builds again. `tests/test_site_workflow.py` checks this.
- The site is built for the root, so the `/Veto/` base path is gone.
Reason: one pipeline gates both the tests and the publish, and the domain comes from the repo rather than a dashboard setting. Cost: the repo now needs two secrets, `CLOUDFLARE_API_TOKEN` (scoped to Workers and the one zone) and `CLOUDFLARE_ACCOUNT_ID`, which D-025 avoided.
Revisit when: the page needs per-pull-request previews (`wrangler preview`).

## D-027: One shared admin token, and a reviewer name nobody checks   (2026-12-12, approvals)
Context: held calls (`require_approval`) stayed `pending_approval` forever. Approving one is the first action that must not be open to the agent, and the API had no authentication.
Options: authenticate the whole API; give each admin an identity; one token for the new admin endpoints only.
Chosen: `VETO_ADMIN_TOKEN`, sent as `Authorization: Bearer`, required by `GET /v1/approvals` and `POST /v1/calls/{id}/approve|deny`. Unset or empty means those endpoints answer 503 and the rest of the API is unchanged. The token is compared in constant time, is only ever read from the environment (never a CLI flag), and is not logged.
- The `reviewer` in a decision is whatever the caller typed. It is recorded, not verified.
Reason: smallest step that keeps an agent from approving itself, and it leaves `/v1/check` exactly as it was. Cost: anyone with the token can sign any name, and one leaked token approves everything until it is rotated. The audit trail is only as good as the people holding the token.
Revisit when: per-admin credentials exist (the feedback feature records an authenticated reviewer).

## D-028: An agent can poll its own call without the admin token   (2026-12-12, approvals)
Context: `@run.guard(wait_for_approval=...)` has to learn the outcome, and the SDK runs inside the agent, which must not hold the admin token.
Options: give agents a second token; let the agent read the call by id.
Chosen: `GET /v1/calls/{call_id}` returns only `{call_id, status, reason}`: no arguments, no reviewer name. It is open like `/v1/check`.
Reason: the agent already knows its call id and its arguments, and learns nothing it could not infer. A call id is a ULID: not a secret, but not guessable in practice. Cost: someone who learns a call id can see that call's status and the reviewer's reason text, so reasons should not hold secrets.
Revisit when: the whole API has authentication. Then this route takes the agent's credential.

## D-029: An approval is for one call, and the call keeps its original verdict   (2026-12-12, approvals)
Context: an approval must never turn into permission for later calls (`future_plans.md`, section 1).
Chosen: approving changes only that call's `status` to `approved` (or `denied`) and records reviewer, reason and time. Its `decision` stays `require_approval`, so the record shows what Veto decided and what a person then did. An approved call joins `history` (it may now run) and reports its result like an allowed call; a denied or still-pending call never enters `history` and cannot report. Every other call, including an identical one, is checked on its own and is held again. Tests: `test_approval_is_bound_to_one_call` (both stores) and `test_approving_one_refund_does_not_release_another`.
Reason: this keeps approval separate from policy: nothing learns from it yet. Cost: a person who wants "always allow refunds like this" cannot say so; that is the next feature (scope on a decision).
Revisit when: decisions carry a scope.


## D-030: Doctor reads traces, and optionally the stored calls   (2026-12-12, rule assistant)
Context: a rule that never fires, errors, or is always overruled is invisible until someone looks. The doctor needs calls to look at.
Options: traces only; the database only; both.
Chosen: `veto rules doctor --traces` (default `./testdata/traces`) works offline. `--database-url` (env `VETO_DATABASE_URL`) also reads the stored calls through the new `Store.list_calls`, and only that source can show a rule people always approve. A rule whose tools never appear in the sample is reported as "no traffic", not as dead. An empty sample is an error.
Reason: the common case is a laptop with trace files, and a thin sample must not cry wolf. Cost: replaying stored calls treats every allowed call as `succeeded`, so a failed lookup is not reproduced (the trace format's known limit), and the doctor's "errors" and "overruled" findings on stored calls can differ a little from what happened live.
Revisit when: stored calls keep their results and history.

## D-031: Only an erroring rule gets a fix, and only one that changes nothing   (2026-12-12, rule assistant)
Context: the doctor can explain four kinds of finding. Fixing them is different: deleting or loosening a rule is a decision about risk, and that is a person's.
Chosen: only "errors at runtime" comes with a fix: `!has(call.args.X) || (<expr>)` for a rule with `on_error: violate`, which makes explicit what the rule already did. It is shown only when the gate (`veto.assist.gate`) finds no decision change on the sample. Dead, overruled and always-approved rules get an explanation and no fix.
Reason: a fix that cannot change behavior cannot make Veto less safe. Cost: the doctor leaves the most useful edits (delete a dead rule, tighten an overruled one) to the person.
Revisit when: feedback (feature 3) says which rules people overrule on purpose.

## D-032: `veto test --suggest` is a bounded search, not a model   (2026-12-12, rule assistant)
Context: after a replay with mismatches, people want the rule edit that fixes them.
Options: ask a model for CEL; search small edits.
Chosen: for a group of misses it ORs one clause (a comparison of a numeric argument with a value seen in the traces, `has(arg)`, or an argument equal to a string seen in the traces) into one rule of the right effect, or ANDs a negated clause into one `require_approval` rule for false holds. A candidate is kept only if it fixes at least one miss and the gate shows nothing else changes. It never loosens a `block` rule to fix a false block. The search stops after 2000 candidates and says so. On the pre-fix starter the refund group is fixed 9 of 9 in about 1.3 s, and many groups get "no fix found" (for example the email probes: 8 of 14 get a `has(call.args.bcc)` clause, which looks overfit and is flagged).
Reason: every answer is checked against every labeled call, which a model's CEL is not, and the labels come from people. Cost: it finds only small edits, and a clause that fits your traces may not fit calls they do not cover.
Revisit when: feedback labels give far more data to check against.

## D-033: `veto rules draft` has three templates; a model may only choose among them   (2026-12-12, rule assistant)
Context: "write a rule from a sentence" is the roadmap's feature 2. A free-form CEL generator would also write its own test cases, and labels the model invented prove nothing (`future_plans.md`, section 3).
Chosen: three templates (email domain allowlist, amount cap, amount needs approval), picked by keywords. A sentence that fits two equally, or none, is refused with the choices listed; it never guesses. Values the sentence lacks come from `--set` (`--set domain=example.com`), and every value is validated before it reaches a CEL string. Each template generates labeled cases; the draft is shown only with `gate: own cases 13/13 pass, existing traces 488 steps, 0 decisions change`. Nothing is written without `--write-rule` (appended as text so comments survive, through a temp file and `os.replace`, refusing a duplicate id or a file the loader would not accept) or `--write-cases`. `--llm` (off by default; `VETO_ASSIST_LLM_URL`, `VETO_ASSIST_LLM_MODEL`, `VETO_ASSIST_LLM_KEY`) lets a chat endpoint pick the template and fill field values from the sentence. Only the sentence is sent, its answer must be one exact JSON shape whose values pass the same checks as `--set`, and any other answer falls back to the keyword match.
Reason: a person can read the whole draft and its cases in a minute, and the model cannot make a rule Veto has not already allowed. Cost: three templates cover few sentences; most get "no template fits".
Revisit when: more templates are needed (add one, with its cases), or feedback gives labeled data for a free-form path.

## D-034: A decision must say what it means   (2026-12-12, approval feedback)
Context: a one-time approval must never turn into permission for later calls (`future_plans.md`, section 1), and a bare yes or no gives later features nothing to learn from.
Options: scope optional with a safe default; scope required.
Chosen: `POST /v1/calls/{id}/approve|deny` needs `scope`: `this_call`, `category` or `suggest`. There is no default. `category` needs at least one condition from a small fixed set: `arg_max` (numeric ceilings), `arg_equals` (exact scalar values) and `agent_id`; the tool is always the call's own. The call being decided must itself satisfy its conditions, or the request is refused (`400 invalid_intent`) and the call stays held. `this_call` and `suggest` take no conditions. A decided call is a 409 before intent is looked at. (This API never answers 422, so every intent problem is a 400.)
Reason: an admin cannot describe a category the call is not in, and cannot say "everything this tool does" by leaving the conditions out. Cost: this broke the approve and deny body and the CLI on purpose (`--scope` is required). The SDK never calls these endpoints, so veto-guard is unchanged.
Revisit when: scopes need more conditions (an organization, a time window) or a scope applies to a rule that already exists.

## D-035: Feedback is its own table, written with the decision   (2026-12-12, approval feedback)
Context: the roadmap wants feedback kept across runs and apart from run history.
Chosen: migration `003_feedback.sql` creates `feedback` (feedback id, call id (unique), run, agent, tool, redacted args, policy version, violations, outcome, reviewer, reason, scope, conditions, `learnable`, time). It has no foreign key to `calls`. `Store.decide_approval(..., feedback)` writes the status change and the row in one transaction (Postgres) or under the run lock (memory), so both happen or neither, and of two admins deciding at once exactly one row exists. `this_call` rows are `learnable: false`. Only an admin decision writes feedback; a tool that ran successfully never does. `GET /v1/feedback?tool=&scope=&limit=` (admin) and `veto feedback list` read it.
Reason: purging feedback must not touch calls, and archiving calls must not erase feedback. Cost: the approve response and the `calls` table still carry the call's real arguments, because the engine needs them to decide; redaction applies where copies multiply. The store method's `feedback` parameter is optional so older callers keep working, which means a store caller can skip it. The HTTP API cannot.
Revisit when: a second consumer of feedback needs a different shape (feature 7 reads `learnable` rows).

## D-036: Redaction by path, retention by a command   (2026-12-12, approval feedback)
Context: copying every argument of every decision into a second table is a privacy cost.
Chosen: `VETO_FEEDBACK_REDACT` is a comma-separated list of dotted paths into the arguments (`card.number,customer.email`). A matching key is removed before the row is built, through lists too (every element). A malformed path stops `veto serve` with exit 2. Retention is `veto feedback purge --older-than-days N` (or `VETO_FEEDBACK_RETENTION_DAYS`), run from cron against the same Postgres database; N must be at least 1. There is no background job in the server.
Reason: a purge you run is one you can see and test. Cost: a path you forget to list is stored; the free-text `reason` is not scanned, so admins must not put secrets in it; the in-memory store has nothing to purge from outside the server process.
Revisit when: argument schemas exist that can say which fields are sensitive.

## D-037: A rule-set version is the loader's hash, stored as canonical YAML   (2026-12-13, policy versions)
Context: rules must be publishable, listable and reversible, and a check's `policy_version` must name a set that can be fetched.
Chosen: a version's id is the hash the loader already computes (`sha256:` plus 12 hex): for the starter files it is the id `veto validate` prints, for published text it is the hash of that text. The stored content is `dump_policies` output, and loading it back gives the same rules (round-trip tests on the starter, the planted fixture and awkward text). Versions are never edited. Publishing text whose id already exists reactivates that row and leaves its content, author and time alone. `locked: true` is an optional rule key; `locked_changes(old, new)` lists locked rules a new set removes, alters or unlocks.
Reason: ids match what people already see, and nothing can drift between what was decided and what is stored. Cost: two texts with the same rules but different bytes are two versions; an id is not a counter.
Revisit when: versions need names or messages.

## D-038: Once the store has an active version, it beats the files   (2026-12-13, policy versions)
Context: `veto serve --policies DIR` loads files at start. With published versions, a restart that reloaded old files would silently undo a rollback or another admin's publish.
Chosen: if the store has no active version, the files are published as the first (author `seed`). If it has one, the store's version is served and a warning says the files on disk differ. The memory store forgets everything on restart, so it always starts from the files.
Reason: a rollback must survive a restart. Cost: editing files and restarting changes nothing once a store holds a version; you publish (`veto policies publish DIR`).
Revisit when: files should be a deploy-time source of truth (a CI step could publish them).

## D-039: Publish and rollback are optimistic; the CLI defaults the parent   (2026-12-13, policy versions)
Context: two admins can start from the same version.
Chosen: `POST /v1/policies` takes the rule set as YAML text, an `author` (recorded as typed, like the reviewer in D-027) and the `parent` it was based on. A stale parent is 409 and changes nothing; so is a stale `expected_active` on `POST /v1/policies/{version}/activate`. Publishing the active version again is a no-op (checked before the parent, so a double submit is not an error). Everything is compiled before it is stored; a set that does not compile, is empty or has a duplicate id is `400 invalid_policies` and nothing changes. `veto policies publish` defaults `--parent` to the version active now and prints it, so one admin needs no flag and a second admin who wants the protection passes the version they started from.
Reason: no lock a person can forget to release, and no half-applied rules. Cost: the CLI default gives no stale protection unless you pass `--parent`; empty sets cannot be published.
Revisit when: admins have their own identities, and a publish can be tied to a reviewer.

## D-040: Other servers follow by polling   (2026-12-13, policy versions)
Context: several servers on one Postgres must serve the same rules within seconds.
Chosen: every `VETO_POLICY_POLL` (default `3s`, `0` off) each server reads the active version and swaps if it differs. A stored version that does not compile is logged once and skipped until the active id changes, and the server keeps serving what it has. Each check reads the live engine once, so it decides and reports on one rule set. LISTEN/NOTIFY is not used.
Reason: polling needs no extra connection and no failure mode of its own. Cost: up to one interval of disagreement between servers after a publish.
Revisit when: sub-second propagation matters.

## D-041: Trusted context is a separate input behind its own token   (2026-12-14, trusted context)
Context: a rule on "claim verified" is worthless if the agent can set the fact, and everything in `args` is the agent's.
Chosen: `POST /v1/check` takes an optional `context` object. If the key is present at all (even `{}`) the request must carry `X-Veto-Context-Token` equal to `VETO_CONTEXT_TOKEN` (constant-time compare). A missing or wrong token, or a server with no token, is `400 untrusted_context` and nothing is stored: no run, no call. A missing and a wrong token get the same message. A `context` that is not an object (including `null`) is `400 invalid_request`. The token header with no `context` is accepted and grants nothing. `veto serve` exits 2 if the context token equals the admin token. The Python SDK does not send context.
Reason: refused beats ignored, because a dropped fact turns "verified" into "unknown" without the sender knowing; a separate token means the agent process, which has neither, cannot supply facts. Cost: one more secret to hold; one token for all backends, no rotation; whoever holds it can assert any fact.
Revisit when: backends need separate identities, or the SDK is used from a backend that should send facts.

## D-042: What rules, storage and feedback do with context   (2026-12-14, trusted context)
Context: facts must be usable in rules, reproducible later, and not leak to the agent.
Chosen: CEL gets a top-level `context` map (`{}` when none), never merged into `call.args`; integers keep their type like `call`; NaN, infinity and lone surrogates fail closed like the same values in args. A fact that is absent is a missing key, so the rule follows its `on_error` (default `violate`). The context is stored with the call (`calls.context`) and shown to admins on approvals and feedback, never on the run or call endpoints agents can read. A retry with the same idempotency key returns the stored call whatever context it carries. Feedback copies the context (`feedback.context`); `VETO_FEEDBACK_REDACT` paths that start with `context.` apply to that copy (prefix removed) and all other paths to the args. Replay traces take an optional `context`.
Reason: one key names one call, so a retry must not re-decide it; admins need to see what the rules saw. Cost: the stored call keeps the real context (only the feedback copy is redacted), so facts with secrets are in the database; past calls' context is not in `history`; an argument literally named `context` cannot be redacted by a path starting `context.`.
Revisit when: facts need types or schemas, or rules need earlier calls' facts.

## D-043: One shadow candidate, kept in the store   (2026-12-15, shadow testing)
Context: a rule change should be seen on real traffic before it decides anything, from any server.
Chosen: one candidate at a time, any stored version except the active one (`400` for the active one or one that does not compile, `404` if unknown). Set and clear are rows in an append-only `shadow_candidates` table (null version means cleared), newest wins. Servers follow it with the same poll as the active version. When the candidate becomes the active version (a publish or rollback to it) the next refresh writes a clearing row, so rolling back later does not bring it back. A stored candidate that does not compile is logged once and skipped.
Reason: the same shape as activations (D-037) and the same propagation (D-040). Cost: one candidate only; up to one poll interval before another server shadows it.
Revisit when: several candidates must be compared at once.

## D-044: The candidate runs after the answer and cannot change it   (2026-12-15, shadow testing)
Context: shadowing must not slow or alter a check.
Chosen: the active decision is made and returned first. The candidate is evaluated in a background task after the response, on the run state and time the active decision used, and its result `{version, decision, violations}` is written to `calls.shadow` (first write wins). Any failure is logged (the type name only) and dropped. Each check reads the live engine and the candidate once. A retry answered from an idempotency key is not shadowed again. The stored latency is measured before the candidate runs.
Reason: the answer, the stored decision and the latency are the active rules' alone. Cost: one more evaluation on the same event loop and one more small write per check, with no sampling.
Revisit when: shadow load matters (sampling, a worker thread or process).

## D-045: What a disagreement is, and what the report reads   (2026-12-15, shadow testing)
Context: admins need to know where a change would alter what happens.
Chosen: a disagreement is a different decision (allow, require_approval, block). Rules that fired on one side only are counted per rule across disagreeing calls (`by_rule`), changes as `active -> candidate` (`by_change`). A call where only the fired rules differ is not a disagreement. The report covers calls whose `shadow.version` is the requested one: `checks`, `disagreements`, `first_at`, `last_at` (the evidence feature 8 needs), the newest 50 disagreements, and counts over at most the newest 5000 disagreements, with `truncated: true` past that. It is derived from the stored calls, so it survives restarts and needs no second log.
Reason: one source of truth, no counters to drift. Cost: calls of a candidate stay in the calls table; counting reads an index on `shadow->>'version'`.
Revisit when: reports must cover very large volumes.

## D-046: Replay from feedback and counterexamples   (2026-12-15, shadow testing)
Context: a candidate must keep what admins decided and must not loosen anything else.
Chosen: `veto test --feedback` adds one case per learnable decision from `GET /v1/feedback` (at most 500): approved must be `allow`, denied must be `require_approval`; `this_call` decisions are skipped. `--counterexamples --baseline DIR` adds, per approved decision, variants labeled with the baseline rules' decisions: just over each `arg_max` limit (`limit + max(1% of it, 0.01)`, two decimals), 0 and -1, x1000, each `arg_equals` value replaced, each context key removed, and the call just over the limit twice in one run. Run ids carry the variant (`cx-<feedback id>-<n>-over-limit-amount`) so a failure names it. Failed or wrong-order lookups are not generated.
Reason: baseline labels make "unchanged" the test, so only the intended change can differ. Cost: the cases use the stored redacted args, so a rule that reads a redacted key fails; a repeat is just over the limit, not the approved call itself, which may legitimately change.
Revisit when: tools declare which call is a lookup, or feedback keeps unredacted args for replay.

## D-047: What a suggestion is   (2026-12-16, rule suggestions)
Context: admins repeat the same approval; a rule should learn it, in the smallest way that cannot loosen anything else.
Chosen: a suggestion is a change to exactly one rule and has one of two templates. **Narrow**: the one `require_approval` rule that held the calls becomes `(old) && !(scope)`. **Hold**: a new `require_approval` rule `hold-<tool>-<8 hex of sha256 of the scope>` whose violation is the scope of calls admins keep denying. The scope is the lowest `arg_max` ceiling among the agreeing decisions, their common `arg_equals` values, and the trusted facts (`context`) every one of them carried with the same value; a clause is built only from names and values that pass the checks in `veto.learn.scope` (plain names, printable ASCII without quote or backslash, finite numbers), never from free text. The scope names the tool when the rule covers more than that tool. A scope is never empty. Decisions with an `agent_id` condition are skipped with a reason. A model, when asked for with `--llm`, may only fill the `arg_max` and `arg_equals` of a `suggest` decision from its reason; each value is checked against the call it was said about (the field exists, an equality matches the call's own value, a ceiling is at least the call's own value), and anything else is refused. It never writes a rule and never runs in a check.
Reason: one small diff a person can read, and nothing in a rule comes from text. Cost: two templates only; facts are matched by equality; agent-specific scopes wait.
Revisit when: admins need other shapes (lists of values, ranges on several fields, per-agent scopes).

## D-048: When Veto proposes   (2026-12-16, rule suggestions)
Context: three approvals that agree are a pattern; one approval or two that disagree are not.
Chosen: only `category` and `suggest` decisions that are learnable (never `this_call`). Decisions group by tool and scope fingerprint (the `arg_equals` items and the names of the `arg_max` fields). A group proposes after `--min-agree` decisions (default 3). No suggestion, and `generate` says why, for: approvals and denials in one group, a scope that overlaps a group of the opposite outcome (a decision's own args satisfy the other's scope), decisions with different trusted-fact keys, more than one rule that held the calls, an empty scope, an agent condition, or a rule that is locked or not in the active set. A narrow suggestion never touches a block rule.
Reason: silence is the safe answer when the evidence disagrees. Cost: a pattern needs several decisions with the same shape before it shows.
Revisit when: groups should merge across near-identical scopes.

## D-049: The gates, and where they run   (2026-12-16, rule suggestions)
Context: a rule that compiles can still be wrong; every check we have should run before a person is asked.
Chosen: `generate` runs, on the whole candidate rule set, before anything is stored: it compiles; exactly one rule differs and none is locked; your labeled traces (the candidate may not get a label wrong that the active rules got right, and may change a decision only on traces inside the scope and toward the intended decision; a label that would have to change is a failure, never relabeled); the feedback cases (no case gets worse; the suggestion's own decisions are judged on the rule being changed, because a stored decision is replayed without the run history it had, so a history rule such as the lookup rule blocks it before and after); and the counterexamples labeled by the active rules (zero changes). A failed gate stores nothing and `generate` prints the check and its detail. The server repeats what it can without your files: it compiles, wants one changed rule that is the named one, refuses locked changes, wants the base to be the active version (`409 stale_suggestion`), refuses the same candidate twice (`409 already_suggested`) and keeps the gate results as sent by an admin client.
Reason: the gates are the code from features 2, 4 and 6, run on the exact candidate. Cost: a client with the admin token can send gate results that were not computed; the shadow run below does not rely on them.
Revisit when: the server should run the gates itself (it would need the traces).

## D-050: Review, shadow and accept   (2026-12-16, rule suggestions)
Context: a person decides, but only about something that has already met real traffic.
Chosen: `veto suggestions list|show|reject|shadow|accept`. `shadow ID` stores the candidate version without activating it and makes it the shadow candidate (D-043). `accept ID` is refused with `409` unless the suggestion is still proposed, its base is still the active version (`stale_suggestion`), and its version has at least `VETO_SUGGEST_MIN_SHADOW` shadowed checks (default 20, a whole number, 0 allowed) with every disagreement inside the scope and going the intended way (`allow` for narrow, `require_approval` for hold) and the scan not truncated (`shadow_not_clean`, with the counts). Then it publishes through `PolicyRuntime.publish(..., actor="learner")`, so a locked rule is refused again, and records the reviewer. The publish and the status change are not one transaction: the publish is idempotent, and of two accepts at once one wins and the other is `409`. A decided suggestion is never "stale". There is no force flag: to skip the shadow run, publish by hand with `veto policies publish`.
Reason: the shadow run is the one gate that is not computed from stored data and cannot be sent by a client. Cost: it needs traffic; a quiet tool never reaches the minimum.
Revisit when: auto-promotion (feature 8) needs the same evidence without a person.

## D-051: Modes and limits per tool   (2026-12-12, auto-activation)
Context: how much Veto may change on its own is the admin's call, tool by tool, and "bounded" must never mean "unbounded".
Chosen: a tool is `manual` (the default, also when nothing is stored), `suggest` or `bounded`. `manual` keeps feedback but proposes nothing: `POST /v1/suggestions` is `409 mode_manual` and `generate` skips the tool and prints the command to change it. `suggest` is feature 7. `bounded` adds the promoter. Limits are strict (unknown keys refused): `equals` (arg to allowed values: the scope must pin the arg to one of them), `ceilings` (arg to number: the scope must cap the arg at or below it), `min_feedback` (5, at least 3), `min_checks` (50), `min_shadow_minutes` (60), `watch_minutes` (120), `min_watch_calls` (20), `max_error_rate` (0.2), `max_mix_shift` (0.3). `bounded` needs at least one of `equals` or `ceilings`. A rollback sets the tool to `suggest` and keeps its limits, so `veto auto set TOOL --mode bounded` turns it back on. There is no organization scope: Veto has no such concept.
Reason: the roadmap's "manual (the default)", taken literally; the limits name the dimensions the spec lists (tool, category, amount, evidence). Cost: after this feature a tool needs one `veto auto set TOOL --mode suggest` before `generate` stores anything.
Revisit when: a tool needs limits that are not an equality or a ceiling on one argument.

## D-052: What may activate by itself   (2026-12-12, auto-activation)
Context: repeated approvals alone must not authorize anything (future_plans §3).
Chosen: only a `narrow` suggestion (it relaxes a hold; `hold` suggestions stay for a person). It activates when all of these hold now: the tool is `bounded`; it is proposed and based on the active version; its scope is inside the limits (a scope that says nothing about a limited arg is outside); it rests on at least `min_feedback` decisions; its shadow run has at least `min_checks` checks, zero unexpected disagreements, was not truncated and began at least `min_shadow_minutes` ago; and no earlier automatic activation of that tool is still being watched. Otherwise it waits, and `veto auto run --dry-run` says why. The promoter loads a candidate into the shadow slot only when the slot is empty. It publishes through `PolicyRuntime.publish(..., actor="learner")`, so a locked rule is refused as for a human accept.
Reason: the shadow run on live traffic is the evidence, and time is part of it. Cost: one tool changes automatically at most once per watch window, and a quiet tool never reaches the check minimum.
Revisit when: automatic `hold` suggestions or several candidates at once are wanted.

## D-053: The activation record   (2026-12-12, auto-activation)
Context: every activation must be explainable afterwards (future_plans §4).
Chosen: `auto_activations` keeps, for each automatic activation: tool, suggestion, the new and the previous version, the rule diff, the evidence (feedback ids and count, shadow checks, disagreements, unexpected, first and last shadow time), the gate results as sent, the authority (`{"kind": "auto", "limits": <the limits used>}`), the time, the watch deadline and a status (`watching`, `confirmed`, `rolled_back`, `superseded`) with its reason and numbers. The suggestion is accepted by `auto`. The feature 1 webhook gets `auto_activated` (tool, versions, rule, suggestion; no call arguments). The publish, the suggestion decision and the record are three writes, not one transaction: a crash between them leaves a published version with no record.
Reason: the record is the audit trail and the watch state in one row. Cost: that crash window. Editing the limits later does not change a record.
Revisit when: the store offers one transaction for publish and record.

## D-054: Watch and roll back   (2026-12-12, auto-activation)
Context: a rule that passed every test can still behave badly on real traffic.
Chosen: for `watch_minutes` after an automatic activation, each pass compares the tool's calls decided by the new version with those the previous version decided in the same-length window before, using the limits the activation recorded. Trouble is an error rate (failed results over reported results) above `max_error_rate` once `min_watch_calls` results were reported, or a decision mix shift (half the sum of absolute differences of the decision shares) above `max_mix_shift` once each window has `min_watch_calls` calls. Trouble reactivates the previous version with the active one as the expected version, records `rolled_back` with the numbers, sets the tool to `suggest`, and sends `auto_rolled_back` to the webhook. If the active version is no longer the one it activated, it records `superseded` and changes nothing: a person's change is never overwritten. At the deadline it records `confirmed`; with too few calls to judge it still records `confirmed` with `judged: false`. A pass never raises and never logs call arguments; a webhook failure is logged and ignored. The pass runs in `veto serve` every `VETO_AUTO_POLL` (default 30s, `0` off) and on demand with `veto auto run`; every write two servers could race on is a compare and set.
Reason: error rate is the plain signal, the mix shift catches a scope that matches more than the shadow run showed. Cost: a quiet tool is not proven safe, only unjudged; thresholds are the admin's to tune.
Revisit when: tools report richer outcomes than succeeded or failed.


## D-055: Observe mode   (2026-12-14, easy start)
Context: nobody turns blocking on in production on day one; they want to see what the rules would do first.
Chosen: `VETO_MODE=observe` is applied in the API's decide callback, not in the engine. A call the rules would block or hold is stored with `decision = allow` and `observed_decision = block | require_approval` (migration 009); `/v1/check` answers `allow`, keeps the `violations`, and adds `observed`. `warn` is unchanged. No approval is created and no webhook fires.
Reason: the engine and the stores keep one meaning of "decision", and every existing reader (history, approvals, feedback) behaves as if the call really ran, because it did. Cost: an observed call counts in `history`, so later rules see it; the old SDK ignores `observed` and only lacks the log line.
Revisit when: a per-tool switch is wanted (observe one tool, enforce the rest).

## D-056: One folder to start in   (2026-12-14, easy start)
Context: the server could only be run from a git clone with `make`.
Chosen: the distribution is `veto-server` (`veto` is another project on PyPI), with console scripts `veto` and `veto-server`; the starter rules ship inside the wheel (`veto/starter/`, kept identical to `policies/starter.yaml` by a test); `veto serve` uses `--policies`, else `./policies`, else the bundled rules. `veto init` writes the rules and a `.env` (mode 0600, random admin token), and every command except `init` reads `./.env` without overriding variables already set.
Reason: `pip install` plus two commands has to work in an empty folder. Cost: a stray `.env` in the current folder changes CLI defaults; the two starter files must be edited together.
Revisit when: more than one starter rule set exists.

## D-057: Dashboard is static files inside the wheel   (2026-12-14, dashboard)
Context: reviewers need a screen, and the install must stay `pip install` plus two commands.
Chosen: plain HTML, CSS and vanilla JS in `src/veto/ui/`, served at `/ui` by the API with `default-src 'self'` CSP. No build step, no CDN, fonts bundled. The DOM is built from text nodes only (a test bans `innerHTML` and friends). The admin token lives in `sessionStorage` and travels in an `Authorization` header, never in a URL.
Reason: agent-chosen strings (tool names, arguments) are shown to a person; parsing them as markup would be an injection path. Cost: no framework helpers, more hand-written DOM code.
Revisit when: the views outgrow hand-written DOM.

## D-058: History and hints rules   (2026-12-14, dashboard)
Context: a held call is easier to judge with what the same user did before, and repeated decisions suggest a rule.
Chosen: "user" is `context.user_id` (string, trusted context only); the window is 7 days; history never includes the held call, so `nth` is earlier calls plus one. Hints reuse `propose()` without its trace gate and are only shown, never applied.
Reason: a count that includes the call itself reads wrong ("4th" for a 3rd). Cost: a user id sent as a number gets no history.
Revisit when: a second identity field is needed.

## D-059: Integrations live in the client package   (2026-12-14, integrations)
Context: people use async code, the OpenAI and Anthropic tool loops, LangChain, LangGraph, CrewAI and MCP clients.
Chosen: everything is in `veto-guard`, which keeps `httpx` as its only dependency. Async tools run the blocking client in a thread (no second HTTP client). Adapters import their framework inside the function and sit behind extras. The MCP proxy is `veto-mcp-proxy` in the SDK, speaks raw newline-delimited JSON-RPC (no `mcp` dependency) and fails closed: batches, repeated keys, unparsable lines and malformed `tools/call` are refused, never forwarded. Blocked and held calls become the tool result (`isError` for MCP), not an exception, so the model can tell its user.
Reason: the proxy runs next to the MCP client, which is not where the server runs; a parser difference between the proxy and the real server is a way to slip a call past the check. Cost: a checked call's outcome is reported when its answer passes back, so a client that pipelines dependent calls may be checked before the earlier outcome is known. CrewAI is tested against a fake of its documented tool contract, not the real package.
Revisit when: held MCP calls should wait for approval instead of answering at once.

## D-060: A rule can say what to do next   (2026-12-14, fix hint)
Context: a blocked agent usually stops or repeats the same call; the rule already knows the missing step.
Chosen: an optional `fix: {tool, hint}` on a rule (tool name pattern as the SDK, hint one line up to 300 characters, at least one of the two). It is data on the violation only: evaluation, shadow and replay are unchanged. A violation caused by a rule erroring carries no fix. `for_model()` adds "Next step: ..." and, for a blocked call, swaps "do not retry" for "take the next step, then try again". The SDK ignores a malformed fix instead of failing the check.
Reason: tested with a local qwen2.5:7b, a refund with no lookup was followed by `lookup_order` in 8 of 8 tries with the fix and 0 of 8 without. Cost: rule text changes the version; the starter rules' version changed. A hint is shown to the model, so it is capped to one line.
Revisit when: a fix should also be applied automatically (Veto running the step), which this does not do.

## D-061: The docs are pages in the site, and the quickstart is run by CI   (2026-12-14, docs site)
Context: the README had grown to 390 lines and its commands could drift from the product without anyone noticing.
Chosen: docs are Markdown pages in `ui/src/pages/docs/` rendered by the existing Astro site; the sidebar is `ui/src/data/docs.json`. The quickstart is `ui/src/data/quickstart.json`: `/start/` renders it and `scripts/check_quickstart.py` runs every block in a clean virtualenv (from freshly built wheels on every PR, from PyPI on demand). The README is a short front door that links every page. `/numbers/` is generated from `docs/BENCHMARKS.md` and `docs/EVAL_LOG.md`. Tests require every rule field the loader accepts to appear in the rules reference, and every old README section to have a page.
Reason: a command nobody runs is wrong sooner or later. Cost: a docs change is a site change, so merging to main deploys it; the PyPI mode of the check fails until `veto-server` is published.
Revisit when: docs need versions per release.
