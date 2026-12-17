# Veto

Veto checks an AI agent's tool calls before they run, against rules you write in [CEL](https://cel.dev). Each call gets `allow`, `block` or `require_approval`, with the rule that decided it. No LLM is involved, so the same call always gets the same answer. Over time it asks you less: it learns from your approvals and proposes rule changes, tested before they apply.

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

## Fewer asks over time

Veto learns from your approvals. When you keep approving the same kind of held call, for example damaged-item refunds up to 250, Veto proposes a change to the rule so those calls go through without asking you again. Calls outside what you approved still come to you.

```bash
veto auto set issue_refund --mode suggest     # every tool starts in manual
veto approvals approve CALL --scope category --max amount=250 --equals category=damaged
# after three approvals that agree
veto suggestions generate --traces mine.jsonl
veto suggestions shadow SUGGESTION_ID         # run it next to the live rules
veto suggestions accept SUGGESTION_ID         # only after 20 live checks agree
```

No model writes the rule. It is built from the limits your reviewers set, then tested before it changes anything: it must change only one rule, keep every past call outside that scope decided the same way, and pass a shadow run on live calls. You accept it, and `veto policies rollback` undoes it. In `bounded` mode a tested suggestion can turn itself on inside limits you set, and turns itself off if the tool starts to misbehave. [More](https://veto.ritvikreddy.dev/docs/suggestions/).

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
