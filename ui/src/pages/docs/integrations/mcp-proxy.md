---
layout: ../../../layouts/Doc.astro
title: MCP proxy
description: Put Veto in front of any MCP server, with no change to the agent or the server.
---

```bash
veto-mcp-proxy --url http://127.0.0.1:8080 -- <server command>
```

In Claude Desktop, or any client with an `mcpServers` config, replace the server's command with the proxy.

```json
{"mcpServers": {"shop": {"command": "veto-mcp-proxy",
  "args": ["--url", "http://127.0.0.1:8080", "--", "npx", "your-mcp-server"]}}}
```

The proxy checks every `tools/call`, forwards the allowed ones, and answers a blocked or held one with an error result the model can read, so the real server never sees it.

It fails closed: Veto unreachable, a batch, a repeated JSON key or a malformed `tools/call` is refused. `--fail-open` runs calls unchecked when Veto is unreachable.

A call is checked as it arrives, so a rule that needs an earlier call's outcome sees it once that call's answer has passed through. Clients that wait for each answer, the usual case, are fine. Example: [mcp_proxy_demo.py](https://github.com/ritvikreddygangula/Veto/blob/main/examples/mcp_proxy_demo.py).

