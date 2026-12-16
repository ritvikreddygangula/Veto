---
layout: ../../../layouts/Doc.astro
title: OpenAI and Anthropic tool loops
description: Check every tool call a model asks for, then send the results back.
---

No decorators: hand the model's tool calls to `run_tool_calls`. It checks each one with Veto, runs the allowed ones, and returns the messages to send back. A blocked or held call comes back as the tool result, in words the model can pass on to the user.

Needs a running server ([quickstart](/start/), step 1) and `pip install veto-guard` in your agent's project (Python 3.12+).

```python
from openai import OpenAI
from veto_guard import Veto, run_tool_calls

client = OpenAI()
veto = Veto("http://127.0.0.1:8080", agent_id="support-bot")
tools = {"lookup_order": lookup_order, "issue_refund": issue_refund}  # your functions


def chat(messages):
    run = veto.start_run()  # one run per conversation, so rules can see earlier calls
    while True:
        reply = client.chat.completions.create(model=MODEL, messages=messages, tools=SCHEMAS)
        msg = reply.choices[0].message
        messages.append(msg)
        if not msg.tool_calls:
            return msg.content
        # A call that needs a person waits up to 120 s for one in the dashboard.
        messages += run_tool_calls(run, msg.tool_calls, tools, wait_for_approval=120)
```

- **Anthropic:** pass `response.content`; you get `tool_result` blocks back. Put them in one `user` message.
- **Async tools:** `await arun_tool_calls(...)`, same arguments.
- **Held calls:** without `wait_for_approval`, a held call returns at once and the model is told a person must approve it. With it, the call waits; if nobody answers in time, the model is told it is still waiting. An approval that arrives after that does not run the call.
- **Veto down:** the call does not run, and the model is told Veto could not be reached.

A version you can run without an API key, with an allowed, a held and a blocked call: [tool_loop.py](https://github.com/ritvikreddygangula/Veto/blob/main/examples/tool_loop.py).
