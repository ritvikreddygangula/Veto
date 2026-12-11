# Veto

Veto checks an AI agent's tool calls before they run. You write the rules in [CEL](https://cel.dev). For each call, Veto answers `allow`, `block` or `require_approval`, and says which rule decided it.

Live page and demo: **https://veto.ritvikreddy.dev**

An agent that reads untrusted text, like a support ticket or a web page, can be talked into doing the wrong thing. You can't fix that by asking the model to be careful. Veto doesn't try to. It checks the action instead: the email the agent is about to send, the refund it is about to issue. The rules are plain expressions, not another model, so the same call in the same situation always gets the same answer, and you can test them like code.

Rules can look at what already happened in the run, for example:

- block a refund unless the same order was looked up first
- block the third identical call in a row
- only allow email to addresses at your own domain

```python
@run.guard
def issue_refund(order_id: str, amount: float) -> dict: ...

issue_refund("A-1001", 900.0)
# raises VetoBlocked, the refund never runs. Three rules flagged it:
#   refund-requires-order-lookup   block              no lookup of A-1001 in this run
#   refund-amount-cap              block              over the 500.0 cap
#   refund-large-needs-approval    require_approval   over 100.0
```

## Numbers

- About 14 µs to check a call against 5 rules in a new run. 1,500 checks per second from one process, with p99 at 4.4 ms. Details and commands in [BENCHMARKS.md](docs/BENCHMARKS.md).
- `make replay` runs the rules against 488 labeled calls. Today it gets all 488 right. CI fails if that drops. The history of misses and fixes is in [EVAL_LOG.md](docs/EVAL_LOG.md).

## Try it

You need Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/ritvikreddygangula/Veto.git && cd Veto
make install
make run          # Veto on 127.0.0.1:8080, with the rules in ./policies
```

In a second terminal, run a scripted agent that hits all three answers:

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

Or chat with a real model whose tools Veto guards. With [Ollama](https://ollama.com):

```bash
ollama pull qwen2.5:7b
LLM_BASE_URL=http://localhost:11434/v1 make chat
```

Type `/ticket` to send it a support ticket with a hidden instruction to email the order to an outside address. After each reply you see what Veto decided for every tool call. A `veto>` line under the reply shows anything Veto stopped, taken from Veto's own record, so it's right even when the model claims otherwise.

Or with curl:

```bash
curl -s localhost:8080/v1/check -H 'Content-Type: application/json' \
  -d '{"run_id": "demo", "tool": "issue_refund", "args": {"order_id": "A-1001", "amount": 42.5}}'
# "decision":"block", because this run never looked up A-1001
```

## Writing rules

Rules live in YAML. `--policies` takes a file or a directory; a directory loads every `.yaml` and `.yml` file in name order.

```yaml
version: 1
policies:
  - id: refund-requires-order-lookup
    tools: [issue_refund]          # tool names, or "*" for all
    effect: block                  # block, require_approval or warn
    violation: >-                  # CEL; true means the call breaks the rule
      !history.exists(h, h.tool == "lookup_order" && h.status == "succeeded" &&
        h.args.order_id == call.args.order_id)
    message: issue_refund called without a successful lookup_order for the same order_id.
```

What a rule can see:

| Name | Contents |
|---|---|
| `call` | `tool`, `args`, `agent_id`, `run_id` |
| `history` | earlier calls that were allowed: `tool`, `args`, `status` (`allowed`, `succeeded` or `failed`), `result`, `at` |
| `attempts` | every earlier call, blocked ones too: `tool`, `args`, `decision`, `at` |
| `run` | `started_at`, `call_count` |
| `now` | the time of the check |

If any `block` rule matches, the call is blocked. Otherwise, if any `require_approval` rule matches, it waits for approval. Otherwise it's allowed. `warn` rules are reported and change nothing.

A rule that errors while running, say on a missing argument, counts as matched, so mistakes fail closed. Set `on_error: ignore` to skip it instead. `make validate` compiles every rule and rejects unknown keys, so a typo fails at startup.

To test rules, write labeled calls (each with the answer you expect) under `testdata/traces` and run `make replay`. It prints precision, recall and every call it got wrong. The starter rules in [policies/starter.yaml](policies/starter.yaml) were tuned this way.

## Python SDK

```bash
pip install veto-guard
```

It depends only on `httpx`.

```python
from veto_guard import Veto, VetoBlocked, ApprovalRequired

veto = Veto("http://127.0.0.1:8080", agent_id="support-bot")
run = veto.start_run()

@run.guard
def issue_refund(order_id: str, amount: float) -> dict: ...

try:
    issue_refund("A-1001", 42.5)
except (VetoBlocked, ApprovalRequired) as exc:
    tool_result = exc.for_model()   # send this back to the model
```

`for_model()` gives the model a short explanation it can pass on to the user:

> Veto blocked the send_email call, so it did not run. Reason: Every recipient (to, cc, bcc) must be a single address at exactly @example.com. Tell the user this action was blocked and why. Do not say it happened, and do not retry the same call.

The rule and call ids are on `exc.violations` and `exc.call_id` for your logs.

If Veto can't be reached, guarded tools raise `VetoUnavailable`. Pass `fail_mode="open"` to run them unchecked instead, with a warning. Retries reuse the same idempotency key, so a call is never recorded twice.

## MCP

[mcp_demo/](mcp_demo/README.md) is an MCP server whose tools Veto guards. When Veto stops a call, the client gets the same explanation as `for_model()`, and the session keeps going. Its README shows how to add it to Claude Desktop. `make mcp-test` runs it end to end.

## Running it for real

Runs are kept in memory by default. To keep them across restarts, or share them between several Veto processes, use Postgres:

```bash
make db-up        # Postgres 17 in Docker
uv run veto serve --store postgres --database-url postgresql://veto:veto@127.0.0.1:5432/veto
```

Each check locks its run, so two servers can't interleave one run's calls. The `veto:veto` login is for local use only.

Docker:

```bash
make docker-build
docker run --rm -p 127.0.0.1:8080:8080 -v "$PWD/policies:/app/policies:ro" veto:dev
```

### API

| Endpoint | What it does |
|---|---|
| `POST /v1/check` | Check a call before it runs. Returns the decision, the rules it broke and a `call_id`. |
| `POST /v1/calls/{call_id}/result` | Report how an allowed call went, so later rules can use it. |
| `GET /v1/runs/{run_id}` | Every call in a run, with its decision and result. |
| `GET /v1/policies` | The loaded rules and their version hash. |
| `GET /healthz` | Health, including the store. |

A block is a normal `200` response. Errors look like `{"error": {"code", "message"}}`.

### Before you expose it

- **There is no authentication.** Veto listens on `127.0.0.1` and warns if you bind it anywhere else. Keep it on a private network.
- **Arguments are stored as sent**, with no redaction. Don't send it data you aren't allowed to keep.
- **Bad input gets a 400, not a crash:** NaN, duplicate keys, deep nesting, huge numbers, bodies over 1 MiB and similar.

## More

- [docs/DECISIONS.md](docs/DECISIONS.md): design decisions and what each one costs
- [docs/BUILD_SPEC.md](docs/BUILD_SPEC.md): the spec this was built from
- [ui/](ui/DESIGN.md): the product page
- [PROGRESS.md](PROGRESS.md): build log

MIT licensed.
