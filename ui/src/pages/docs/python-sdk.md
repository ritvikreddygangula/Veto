---
layout: ../../layouts/Doc.astro
title: Python SDK
description: Guard a tool with one line. Blocked and held calls raise errors that explain themselves to the model.
---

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
