# Veto

Veto checks an AI agent's tool calls before they run, against rules you write in [CEL](https://cel.dev). Each call gets `allow`, `block` or `require_approval`, with the rule that decided it. No LLM is involved, so the same call always gets the same answer.

Demo: **https://veto.ritvikreddy.dev**

```python
@run.guard
def issue_refund(order_id: str, amount: float) -> dict: ...


issue_refund("A-1001", 900.0)  # raises VetoBlocked: no lookup of A-1001 first, over the 500 cap
```

About 14 µs per check, and 488 of 488 labeled test calls decided correctly ([benchmarks](docs/BENCHMARKS.md), [eval log](docs/EVAL_LOG.md)).

## Try it

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/ritvikreddygangula/Veto.git && cd Veto
make install
make run                                      # Veto on 127.0.0.1:8080
uv run python examples/support_agent.py       # in a second terminal: allow, approval, block
```

To chat with a real model whose tools Veto guards (`/ticket` sends a prompt injection):

```bash
LLM_BASE_URL=http://localhost:11434/v1 make chat   # Ollama with qwen2.5:7b
```

## Rules

```yaml
version: 1
policies:
  - id: refund-requires-order-lookup
    tools: [issue_refund]
    effect: block                  # block, require_approval or warn
    violation: >-                  # true means the call breaks the rule
      !history.exists(h, h.tool == "lookup_order" && h.status == "succeeded" &&
        h.args.order_id == call.args.order_id)
    message: issue_refund called without a successful lookup_order for the same order_id.
```

Rules can use `call` (tool, args), `history` (earlier allowed calls and how they went), `attempts` (every earlier call, blocked ones too), `run` and `now`. Any matching `block` rule blocks; otherwise any `require_approval` rule holds the call. A rule that errors counts as matched.

`make validate` checks the rules. `make replay` runs them against labeled calls in `testdata/traces` and lists every wrong answer.

## Python SDK

```bash
pip install veto-guard
```

```python
from veto_guard import Veto, VetoBlocked, ApprovalRequired

run = Veto("http://127.0.0.1:8080", agent_id="support-bot").start_run()


@run.guard
def issue_refund(order_id: str, amount: float) -> dict: ...


try:
    issue_refund("A-1001", 42.5)
except (VetoBlocked, ApprovalRequired) as exc:
    tool_result = exc.for_model()  # what was stopped and why, for the model to tell the user
```

If Veto is down, guarded tools raise `VetoUnavailable` (or run unchecked with `fail_mode="open"`).

For MCP clients like Claude Desktop, see [mcp_demo/](mcp_demo/README.md).

## Deploying

```bash
make docker-build && make docker-run                                # Docker
uv run veto serve --store postgres --database-url postgresql://...  # keep runs in Postgres
```

| Endpoint | |
|---|---|
| `POST /v1/check` | Check a call; returns the decision, broken rules and a `call_id` |
| `POST /v1/calls/{call_id}/result` | Report how an allowed call went |
| `GET /v1/runs/{run_id}` | Every call in a run |
| `GET /v1/policies` | Loaded rules |

There is no authentication, and arguments are stored as sent. Keep Veto on a private network.

MIT licensed. Design notes: [docs/DECISIONS.md](docs/DECISIONS.md).
