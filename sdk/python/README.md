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
    print(exc)  # feed this back to the model as the tool error
```

Depends only on `httpx`. Sync only.
