# veto-guard

The Python client for [Veto](https://github.com/ritvikreddygangula/Veto). It checks every agent tool call against your policies before the tool runs.

```python
from veto_guard import Veto, VetoBlocked

veto = Veto("http://127.0.0.1:8080", agent_id="support-bot")
run = veto.start_run()


@run.guard
def issue_refund(order_id: str, amount: float) -> dict: ...


try:
    issue_refund("A-1001", 42.5)
except VetoBlocked as exc:
    tool_result = exc.for_model()  # give this to the model as the tool result
```

`for_model()` says which call was stopped, that it did not run, Veto's reason, and that the model should tell the user rather than claim it happened. `ApprovalRequired` has it too. The ids are on `exc.call_id` and `exc.violations`; `str(exc)` is the short form with them.

## Waiting for a person

A call Veto holds for approval raises `ApprovalRequired` at once. To wait for an admin instead:

```python
@run.guard(wait_for_approval=30)  # seconds
def issue_refund(order_id: str, amount: float) -> dict: ...
```

If a person approves, the tool runs and its result is reported as usual. If they deny it, `VetoBlocked` is raised with their reason. If nobody answers in time, `ApprovalRequired` is raised and its `for_model()` says Veto is still waiting for a person. Pass `on_pending=lambda call_id, tool: ...` to be told when the wait starts. Without `wait_for_approval`, nothing changes. `run.wait_for_approval(call_id, timeout=30)` does the polling by itself and returns `"approved"`, `"denied"` or `"pending"`. Errors reaching Veto are raised, never treated as approval.

Depends only on `httpx`. Sync and async tools. Adapters for the OpenAI/Anthropic tool loop, LangChain/LangGraph, CrewAI and a stdio MCP proxy (`veto-mcp-proxy`) are in the [repo README](https://github.com/ritvikreddygangula/Veto#integrations).
