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

Depends only on `httpx`. Sync only.
