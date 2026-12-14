---
layout: ../../../layouts/Doc.astro
title: LangChain and LangGraph
description: Wrap LangChain tools so every call is checked first.
---

```bash
pip install "veto-guard[langchain]"
```

```python
from veto_guard.langchain import protect_tools

tools = protect_tools(run, tools)
```

LangGraph's `ToolNode` takes the same tools. Pass `raise_on_block=True` if you want the exception instead of a message to the model. Example: [langchain_tools.py](https://github.com/ritvikreddygangula/Veto/blob/main/examples/langchain_tools.py).

