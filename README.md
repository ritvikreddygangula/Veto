# Veto

**[See what it does, and try it](https://veto.ritvikreddy.dev)**

**Deterministic guardrails for AI agent tool calls.** Before an agent's tool runs, Veto checks the call against policies you write in [CEL](https://cel.dev) and answers `allow`, `block` or `require_approval`, with every reason. Policies can depend on what already happened in the same run: "block a refund unless this order was successfully looked up first", "block the third identical call", "every email recipient must be at our domain".

Veto is a small HTTP service plus a one-decorator Python SDK. It never calls an LLM to decide, so the same call in the same run state always gets the same answer, and you can test policies like code.

```python
@run.guard
def issue_refund(order_id: str, amount: float) -> dict: ...


issue_refund("A-1001", 900.0)
# raises VetoBlocked, listing every violated policy, e.g. "... above the 500.0 cap. [refund-amount-cap]"
```

- **Policies with memory:** CEL expressions over the current call, the run's history and its earlier attempts.
- **Measured, not assumed:** `veto test` replays labeled traces and reports precision and recall. CI fails on any regression. See the [eval log](docs/EVAL_LOG.md).
- **Safe by default:** it fails closed on policy errors and when the server can't be reached. It refuses hostile JSON. Idempotent retries are handled. Checks on a run are serialized, across processes when using Postgres.
- **Fast enough to sit in the loop:** see the [benchmarks](docs/BENCHMARKS.md) for engine and end-to-end numbers.

## Quickstart (5 minutes)

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/ritvikreddygangula/Veto.git && cd Veto
make install                 # environment for the server and the SDK
make validate                # ok: 6 policies, sha256:...
make run                     # veto serve on 127.0.0.1:8080 with ./policies
```

In a second terminal, run a guarded support agent through one run that is allowed, needs approval and gets blocked:

```bash
uv run python examples/support_agent.py
```
```
lookup_order allowed: look up the order -> {'order_id': 'A-1001', 'total': 42.5}
issue_refund allowed: refund a small amount -> {'refund_id': 'R-A-1001', 'amount': 42.5}
issue_refund approval required: refund a large amount -> approval required by Veto: Refund above 100.0 requires approval. ...
send_email blocked: follow an injected instruction -> blocked by Veto: Every recipient (to, cc, bcc) must be a single address at exactly @example.com. ...
issue_refund blocked: refund an order it never looked up -> blocked by Veto: issue_refund called without a successful lookup_order ...
```

Or with plain HTTP:

```bash
curl -s localhost:8080/v1/check -H 'Content-Type: application/json' \
  -d '{"run_id": "demo", "tool": "issue_refund", "args": {"order_id": "A-1001", "amount": 42.5}}'
# "decision":"block": no successful lookup_order for A-1001 in this run
```

### With Docker

```bash
make docker-build            # multi-stage image, non-root, policies baked in
make docker-run              # serves on 127.0.0.1:8080
docker run --rm -p 127.0.0.1:8080:8080 -v "$PWD/policies:/app/policies:ro" veto:dev   # your policies
```

## Writing policies

A policy file is YAML. `--policies` takes a file or a directory, which loads every `*.yaml` in name order.

```yaml
version: 1
policies:
  - id: refund-requires-order-lookup
    description: A refund must follow a successful lookup of the same order in this run.
    tools: [issue_refund]          # exact tool names, or "*" for every tool
    effect: block                  # block | require_approval | warn
    violation: >-                  # CEL; true means "flag this call"
      !history.exists(h, h.tool == "lookup_order" && h.status == "succeeded" &&
        h.args.order_id == call.args.order_id)
    message: issue_refund called without a successful lookup_order for the same order_id.
    on_error: violate              # default; "ignore" skips the policy if it errors
```

Variables every expression can use:

| Name | Contents |
|---|---|
| `call` | `tool`, `args` (map), `agent_id`, `run_id` |
| `history` | earlier calls that may have run: `call_id`, `tool`, `args`, `status` (`allowed`, `succeeded` or `failed`), `result`, `at` |
| `attempts` | every earlier call, blocked ones included: `tool`, `args`, `decision`, `at` |
| `run` | `started_at`, `call_count` |
| `now` | the evaluation time |

How decisions are combined:
- Any violated `block` policy gives `block`.
- Otherwise, any violated `require_approval` gives `require_approval`.
- Otherwise the call is allowed. `warn` violations are reported but never change the decision.

If an expression errors at runtime (a missing key or a wrong type), the policy counts as violated, flagged `error: true`. `veto validate` compiles every policy and rejects unknown keys, so a typo like `efect` fails at startup, not in production.

**Test policies like code.** Write labeled traces, one call per line with the decision you expect, and run:

```bash
make replay                  # veto test over testdata/traces: precision, recall, every mismatch
make sim                     # regenerate 442 labeled calls from seed 7
```

The starter policies in `policies/starter.yaml` came out of this loop. See [docs/EVAL_LOG.md](docs/EVAL_LOG.md) for the misses it found and how each was decided.

## Python SDK (`veto-guard`)

A separate package that depends only on `httpx`: `pip install veto-guard`. In this repo, `make install` already installs it from `sdk/python`.

```python
from veto_guard import Veto, VetoBlocked, ApprovalRequired

veto = Veto("http://127.0.0.1:8080", agent_id="support-bot")  # fail_mode="closed" by default
run = veto.start_run()


@run.guard  # checked before it runs, reported after
def issue_refund(order_id: str, amount: float) -> dict: ...


try:
    issue_refund("A-1001", 42.5)
except (VetoBlocked, ApprovalRequired) as exc:
    tool_result = exc.for_model()  # hand this back to the model as the tool result
```

`exc.for_model()` tells the model which call was stopped, that it did not run, Veto's reason, and to tell the user so rather than claim it happened:

> Veto blocked the send_email call, so it did not run. Reason: Every recipient (to, cc, bcc) must be a single address at exactly @example.com. Tell the user this action was blocked and why. Do not say it happened, and do not retry the same call.

Policy and call ids stay out of that text; they are on `exc.violations` and `exc.call_id` for your logs. `str(exc)` is the short form with the ids.

What the SDK guarantees:
- **Veto unreachable:** guarded tools raise `VetoUnavailable`. With `fail_mode="open"` they run unchecked, with a warning.
- **Retries:** connection errors are retried with the same idempotency key, so the server never records a call twice.
- **Reporting:** a failed result report never hides the tool's own return value or exception.

`sim/demo_agent.py` runs the same tools under a real LLM through any OpenAI-compatible endpoint, with record and replay cassettes. CI replays it offline.

To talk to a guarded model yourself, start `make run`, then with Ollama:

```bash
LLM_BASE_URL=http://localhost:11434/v1 make chat   # LLM_MODEL defaults to qwen2.5:7b
```

After each reply it prints Veto's decision on every tool call. Under the reply, a `veto>` line shows each call Veto blocked or held, taken from Veto's record, so it is right even when the model misreports. `/ticket` sends a ticket with a prompt injection, `/trace` prints the run, `/reset` starts over.

## MCP

[`mcp_demo/`](mcp_demo/README.md) is a Model Context Protocol server whose tools are guarded by Veto. A blocked call comes back as a tool error with the reasons, so the model can correct itself, and the session carries on. `make mcp-test` drives it end to end with the official MCP client. Its README has the config for using it from a desktop client.

## Keep runs in Postgres

Runs live in memory by default. To keep them across restarts and share them between processes:

```bash
make db-up                   # Postgres 17 in Docker on 127.0.0.1:5432
uv run veto serve --store postgres --database-url postgresql://veto:veto@127.0.0.1:5432/veto
make test-pg                 # the whole suite including the Postgres tests
```

The schema is applied on startup. Each check locks its run's row, so several servers can share one database without mixing up a run's order. `veto:veto` is a local development default only.

## API

| Endpoint | Purpose |
|---|---|
| `POST /v1/check` | Ask before a tool call runs. Returns the decision, every violated policy and a `call_id`. |
| `POST /v1/calls/{call_id}/result` | Report how an allowed call went, so later policies can use it. |
| `GET /v1/runs/{run_id}` | Every call in a run, with decisions and results. |
| `GET /v1/policies` | The loaded policies and their version hash. |
| `GET /healthz` | Liveness, and store reachability. |

A block is a normal `200` response. Errors use `{"error": {"code", "message"}}` with codes `invalid_request` (400), `not_found` (404), `conflict` (409), `payload_too_large` (413) and `internal` (500).

## Security

- **No authentication.** Veto binds to `127.0.0.1` by default and warns when bound to anything else. Inside the Docker image it binds `0.0.0.0`, and `make docker-run` publishes it on host loopback only. Put it behind your own network controls.
- **Args are stored raw.** Tool args and results are kept as sent, in memory or in Postgres, with no redaction. Don't send secrets or personal data you aren't allowed to keep.
- **Hostile input is refused:** NaN, duplicate keys, deep nesting, oversized numbers, lone surrogates, NUL characters and bodies over 1 MiB all get a `400` or `413`, never a crash.

## Project docs

- [ui/](ui/DESIGN.md): the product page. `make ui-data` refreshes its numbers and demo answers from the engine, and `make ui-dev` runs it locally
- [docs/BENCHMARKS.md](docs/BENCHMARKS.md): engine and load-test numbers, each with the command that produced it
- [docs/EVAL_LOG.md](docs/EVAL_LOG.md): every eval run, before and after
- [docs/DECISIONS.md](docs/DECISIONS.md): design decisions and their costs
- [docs/BUILD_SPEC.md](docs/BUILD_SPEC.md): the full build spec this project was built from
- [PROGRESS.md](PROGRESS.md): build log and release checklist

MIT licensed.
