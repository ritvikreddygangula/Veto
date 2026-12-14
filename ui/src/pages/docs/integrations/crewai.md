---
layout: ../../../layouts/Doc.astro
title: CrewAI
description: Wrap CrewAI tools so every call is checked first.
---

```bash
pip install "veto-guard[crewai]"
```

```python
from veto_guard.crewai import protect_tools

tools = protect_tools(run, tools)
```

Pass `raise_on_block=True` if you want the exception instead of a message to the model. Example: [crewai_tools.py](https://github.com/ritvikreddygangula/Veto/blob/main/examples/crewai_tools.py).

