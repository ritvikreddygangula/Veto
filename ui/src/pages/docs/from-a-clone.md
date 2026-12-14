---
layout: ../../layouts/Doc.astro
title: Try it from a clone
description: Run the server from a git clone, with the demo agent, the Ollama chat and the test suite.
---

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/ritvikreddygangula/Veto.git && cd Veto
make install
make run                                      # Veto on 127.0.0.1:8080
uv run python examples/support_agent.py       # in a second terminal: allow, approval, block
```

To chat with a real model whose tools Veto guards (`/ticket` sends a prompt injection):

```bash
LLM_BASE_URL=http://localhost:11434/v1 make chat   # Ollama with qwen2.5:7b
```
