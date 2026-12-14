"""See veto-mcp-proxy check MCP tool calls. Needs only veto-guard and a running Veto server.

    uv run veto serve            # in one terminal
    uv run python examples/mcp_proxy_demo.py

This file plays both parts: a tiny stdio MCP server (`--server`) and a scripted client that
talks to it through the proxy. In real use you point your MCP client at the proxy instead:

    {"mcpServers": {"shop": {"command": "veto-mcp-proxy",
        "args": ["--url", "http://127.0.0.1:8080", "--", "npx", "your-mcp-server"]}}}
"""

from __future__ import annotations

import io
import json
import os
import sys
import time
from collections.abc import Iterator
from typing import Any

URL = os.environ.get("VETO_URL", "http://127.0.0.1:8080")


def serve() -> None:
    for line in sys.stdin:
        msg = json.loads(line)
        if msg.get("method") != "tools/call":
            continue
        name = msg["params"]["name"]
        text = f"ran {name}"
        out = {
            "jsonrpc": "2.0",
            "id": msg["id"],
            "result": {"content": [{"type": "text", "text": text}]},
        }
        print(json.dumps(out), flush=True)


def tool_call(mid: int, name: str, **arguments: Any) -> str:
    msg = {
        "jsonrpc": "2.0",
        "id": mid,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    return json.dumps(msg) + "\n"


def main() -> None:
    from veto_guard import Veto
    from veto_guard.mcp_proxy import run_proxy

    script = [
        tool_call(1, "lookup_order", order_id="A-1"),
        tool_call(2, "issue_refund", order_id="A-1", amount=150),
        tool_call(3, "issue_refund", order_id="Z-9", amount=900),
    ]
    out = io.StringIO()

    def client() -> Iterator[str]:
        # Like a real client: send a call, wait for its answer, then send the next. Veto sees a
        # call's outcome only after the answer has passed through, so later rules can use it.
        for sent, line in enumerate(script, start=1):
            yield line
            for _ in range(200):
                if len(out.getvalue().splitlines()) >= sent:
                    break
                time.sleep(0.05)

    with Veto(URL, agent_id="mcp-proxy-demo", timeout=2.0) as veto:
        run_proxy(veto, [sys.executable, __file__, "--server"], client(), out)  # type: ignore[arg-type]
    labels = {1: "allowed", 2: "held", 3: "blocked"}
    for line in out.getvalue().splitlines():
        reply = json.loads(line)
        result = reply["result"]
        print(f"{labels[reply['id']]}: isError={result.get('isError', False)}")
        print(f"  {result['content'][0]['text']}\n")


if __name__ == "__main__":
    serve() if "--server" in sys.argv else main()
