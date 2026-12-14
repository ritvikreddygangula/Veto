---
layout: ../../../layouts/Doc.astro
title: OpenAI and Anthropic tool loops
description: Check every tool call a model asks for, then send the results back.
---

Install `veto-guard`, then hand the model's tool calls to `run_tool_calls`. It returns the messages to send back. Use `arun_tool_calls` for async tools.

```python
from veto_guard import run_tool_calls

messages += run_tool_calls(run, response_tool_calls, tools)
```

A blocked or held call comes back to the model as the tool result, in words it can pass on to the user, and the agent carries on. A runnable example with an allowed, a held and a blocked call: [tool_loop.py](https://github.com/ritvikreddygangula/Veto/blob/main/examples/tool_loop.py).

Async tools need nothing special: put `@run.guard` on an `async def`.

