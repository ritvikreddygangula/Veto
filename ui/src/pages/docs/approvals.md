---
layout: ../../layouts/Doc.astro
title: Approvals
description: What happens to a call a rule holds for a person, and how the agent waits for the answer.
---

A rule with `effect: require_approval` holds the call until a person decides. Start the server with an admin token, then answer from a second terminal:

```bash
export VETO_ADMIN_TOKEN=pick-a-long-random-string
uv run veto serve &
uv run veto approvals list
uv run veto approvals approve call_01J... --scope this_call --reviewer dana --reason "damaged item"
uv run veto approvals deny call_01J... --scope this_call --reason "not damaged"
```

Every decision says what it means with `--scope`, and a bare yes or no is refused:

| `--scope` | Meaning |
|---|---|
| `this_call` | Just this call. Stored as feedback, marked not for learning. |
| `category` | Calls like this one. Needs `--max NAME=NUMBER`, `--equals NAME=VALUE` or `--agent ID` (repeat as needed), and the call must itself fit them. |
| `suggest` | Feedback for a later rule proposal. Changes no rule. |

```bash
uv run veto approvals approve call_01J... --scope category --max amount=500 --agent support-bot
uv run veto feedback list
```

```
01M9NWDGN022VE6ZG97Q5NJETC  approved  category  issue_refund  dana  damaged item
```

Each decision is kept as feedback, apart from run history, with the call's arguments, the rule version, the rules that held it, who decided, why and the scope. Set `VETO_FEEDBACK_REDACT=card.number,customer.email` (dotted paths into the arguments) to drop those keys before they are stored; the `reason` text is not scanned, so keep secrets out of it. Delete old feedback from cron with `veto feedback purge --older-than-days 90 --database-url ...` (or set `VETO_FEEDBACK_RETENTION_DAYS`). `GET /v1/feedback?tool=&scope=` needs the admin token.

Without `VETO_ADMIN_TOKEN` the approval endpoints answer 503 and nothing can be approved. An approval covers that one call and its arguments, nothing else: an identical second call is held again. Deciding a call twice, or one that was not held, is a 409.

To make the agent wait for the answer, guard the tool with a timeout in seconds:

```python
@run.guard(wait_for_approval=30)
def issue_refund(order_id: str, amount: float) -> dict: ...
```

If it is approved the tool runs. If it is denied, `VetoBlocked` is raised with the reviewer's reason. If nobody answers in time, `ApprovalRequired` is raised, and its `for_model()` says Veto is still waiting for a person.

Set `VETO_APPROVAL_WEBHOOK` to an http(s) URL to be told about each new held call. Veto POSTs JSON with the tool, its arguments, the reasons, and (if `VETO_PUBLIC_URL` is set) the approve endpoint. Arguments are included, so point it only at somewhere that may see them. It is sent after the check has answered, and a failure is logged, never raised. `make chat` waits for approval for `CHAT_APPROVAL_WAIT` seconds (default 120).

For MCP clients like Claude Desktop, see [mcp_demo/](https://github.com/ritvikreddygangula/Veto/blob/main/mcp_demo/README.md).
