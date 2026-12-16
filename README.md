# Veto

Veto checks an AI agent's tool calls before they run, against rules you write in [CEL](https://cel.dev). Each call gets `allow`, `block` or `require_approval`, with the rule that decided it. No LLM is involved, so the same call always gets the same answer.

Demo: **https://veto.ritvikreddy.dev**

```python
@run.guard
def issue_refund(order_id: str, amount: float) -> dict: ...


issue_refund("A-1001", 900.0)  # raises VetoBlocked: no lookup of A-1001 first, over the 500 cap
```

Rules evaluate in about 14 µs (the engine alone; a check through the server takes about 1 ms). 488 of 488 labeled test calls, which we wrote ourselves, are decided correctly ([benchmarks](docs/BENCHMARKS.md), [eval log](docs/EVAL_LOG.md)).

## Quick start

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/). No clone. Your agent's project needs 3.12+ too, for `veto-guard`.

```bash
mkdir my-agent && cd my-agent
uvx --from veto-server veto init      # rules in ./policies and an admin token in ./.env
uvx --from veto-server veto serve     # Veto on 127.0.0.1:8080
```

`veto init` prints the four lines to put in front of a tool in your agent (`pip install veto-guard`). The [5-minute quickstart](https://veto.ritvikreddy.dev/start/) goes on from there, and CI runs every command on it.

## Observe first

Not ready to block anything? Start the server with `VETO_MODE=observe`. Every call runs, Veto records what the rules would have decided, and nothing is blocked or held. Switch to the default `VETO_MODE=enforce` when the log looks right. [More](https://veto.ritvikreddy.dev/docs/observe-mode/).

## Docs

**Start**

- [Docs home](https://veto.ritvikreddy.dev/docs/)
- [5-minute quickstart](https://veto.ritvikreddy.dev/start/)
- [Observe first](https://veto.ritvikreddy.dev/docs/observe-mode/)
- [Try it from a clone](https://veto.ritvikreddy.dev/docs/from-a-clone/)

**Write rules**

- [Rules](https://veto.ritvikreddy.dev/docs/rules/)
- [Trusted facts](https://veto.ritvikreddy.dev/docs/trusted-context/)
- [Rules that help you write rules](https://veto.ritvikreddy.dev/docs/rule-assistant/)
- [Shadow testing](https://veto.ritvikreddy.dev/docs/shadow-testing/)
- [Rule versions](https://veto.ritvikreddy.dev/docs/versions/)
- [Rule suggestions](https://veto.ritvikreddy.dev/docs/suggestions/)

**Connect your agent**

- [Python SDK](https://veto.ritvikreddy.dev/docs/python-sdk/)
- [OpenAI and Anthropic tool loops](https://veto.ritvikreddy.dev/docs/integrations/tool-loop/)
- [LangChain and LangGraph](https://veto.ritvikreddy.dev/docs/integrations/langchain/)
- [CrewAI](https://veto.ritvikreddy.dev/docs/integrations/crewai/)
- [MCP proxy](https://veto.ritvikreddy.dev/docs/integrations/mcp-proxy/)

**Run it**

- [Dashboard](https://veto.ritvikreddy.dev/docs/dashboard/)
- [Approvals](https://veto.ritvikreddy.dev/docs/approvals/)
- [Deploying](https://veto.ritvikreddy.dev/docs/deploying/)

The numbers behind the claims above are on [https://veto.ritvikreddy.dev/numbers/](https://veto.ritvikreddy.dev/numbers/), each with the command that produced it.

## From a clone

`make install`, then `make test` and `make walkthrough`. [Details](https://veto.ritvikreddy.dev/docs/from-a-clone/).

MIT licensed. Design notes: [docs/DECISIONS.md](docs/DECISIONS.md).
