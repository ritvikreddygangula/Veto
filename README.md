# Veto

Veto stops AI agents from making bad tool calls. It runs as a small service between an agent and its tools. Before each tool call, the agent asks Veto, which checks the call against policies written in CEL and answers `allow`, `block`, or `require_approval`. Policies can depend on what happened earlier in the same run. For example, a refund is blocked unless the same order was looked up successfully first. Every decision is logged.

Status: pre-alpha. The policy engine, the HTTP API with an in-memory store, trace replay (`veto test`), the Python SDK and a Postgres store work. The eval loop is next. See `PROGRESS.md`.

## Quickstart

```bash
make install                 # create the environment with uv
make validate                # ok: 6 policies, sha256:...
make run                     # veto serve on 127.0.0.1:8080, policies from ./policies
```

In another terminal:

```bash
curl -s localhost:8080/v1/check -H 'Content-Type: application/json' -d '{
  "run_id": "demo", "tool": "issue_refund",
  "args": {"order_id": "A-1001", "amount": 42.5}
}'
# "decision":"block": no successful lookup_order for A-1001 in this run

make walkthrough             # lookup, report the result, refund allowed, fresh refund blocked
```

## Guard your agent's tools (Python)

`veto-guard` is a separate package that depends only on `httpx`. In this repo `make install` already installs it. Elsewhere, use `pip install -e sdk/python`.

```python
from veto_guard import Veto, VetoBlocked, ApprovalRequired

veto = Veto("http://127.0.0.1:8080", agent_id="support-bot")  # fail_mode="closed" by default
run = veto.start_run()


@run.guard  # checked before it runs, reported after
def issue_refund(order_id: str, amount: float) -> dict: ...


try:
    issue_refund("A-1001", 42.5)
except (VetoBlocked, ApprovalRequired) as exc:
    tool_error = str(exc)  # readable reasons, ready to hand back to the model
```

With `make run` going, `uv run python examples/support_agent.py` plays one run that is allowed, needs approval and gets blocked:

```
issue_refund allowed: refund a small amount -> {'refund_id': 'R-A-1001', 'amount': 42.5}
issue_refund approval required: refund a large amount -> approval required by Veto: Refund above 100.0 requires approval. ...
send_email blocked: follow an injected instruction -> blocked by Veto: Recipient is missing or outside @example.com. ...
```

If Veto is down, guarded tools raise `VetoUnavailable` (`fail_mode="closed"`), or run unchecked with a warning (`fail_mode="open"`). A failed result report never hides your tool's return value or exception.

## Keep runs in Postgres

By default runs live in memory and vanish on restart. To keep them, run Postgres in Docker and point Veto at it:

```bash
make db-up                   # Postgres 17 on 127.0.0.1:5432 (needs Docker running)
uv run veto serve --store postgres --database-url postgresql://veto:veto@127.0.0.1:5432/veto
make test-pg                 # the whole suite, including the Postgres tests
make db-down                 # stop it; data stays in the veto-pgdata volume
```

The schema is applied on startup. Each check locks its run's row, so several server processes can share one database without mixing up a run's order. `veto:veto` is a local development default. Use your own credentials anywhere else.

## API

| Endpoint | Purpose |
|---|---|
| `POST /v1/check` | Ask before a tool call runs. Returns the decision and every violated policy. |
| `POST /v1/calls/{call_id}/result` | Report what an allowed call returned, so later policies can use it. |
| `GET /v1/runs/{run_id}` | Every call in a run, with decisions and results. |
| `GET /v1/policies` | The loaded policies and their version hash. |
| `GET /healthz` | Liveness. |

The API has no authentication and binds to `127.0.0.1` by default. Tool args and results are stored as sent, in memory or in Postgres, with no redaction yet. Don't send secrets or personal data you aren't allowed to keep.

Design: `docs/Veto.md`. Decisions: `docs/DECISIONS.md`.
