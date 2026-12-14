"""Guard the tool loop of an OpenAI or Anthropic agent. No API key needed: the model's tool
calls are scripted, in the exact shapes the two APIs return.

Start a server (`uv run veto serve`), then:

    uv run python examples/tool_loop.py

You will see one lookup allowed, a refund of 150 held for a person, and a refund of 900
blocked. In a real agent, `tool_calls` is `response.choices[0].message.tool_calls` (OpenAI)
or `response.content` (Anthropic), and the returned messages go back to the model.
"""

from __future__ import annotations

import json
import os
from typing import Any

from veto_guard import Veto, run_tool_calls

URL = os.environ.get("VETO_URL", "http://127.0.0.1:8080")


def lookup_order(order_id: str) -> dict[str, Any]:
    return {"order_id": order_id, "total": 150.0}


def issue_refund(order_id: str, amount: float) -> dict[str, Any]:
    return {"refunded": amount}


TOOLS = {"lookup_order": lookup_order, "issue_refund": issue_refund}


def openai_call(id: str, name: str, **args: Any) -> dict[str, Any]:
    return {"id": id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def anthropic_call(id: str, name: str, **args: Any) -> dict[str, Any]:
    return {"type": "tool_use", "id": id, "name": name, "input": args}


def main() -> None:
    with Veto(URL, agent_id="tool-loop-demo", timeout=2.0) as veto:
        run = veto.start_run()
        steps = [
            ("allowed (OpenAI shape)", [openai_call("c1", "lookup_order", order_id="A-1")]),
            (
                "held (Anthropic shape)",
                [anthropic_call("t1", "issue_refund", order_id="A-1", amount=150)],
            ),
            (
                "blocked (OpenAI shape)",
                [openai_call("c2", "issue_refund", order_id="Z-9", amount=900)],
            ),
        ]
        for label, calls in steps:
            [message] = run_tool_calls(run, calls, TOOLS)
            print(f"{label}:\n  {message}\n")


if __name__ == "__main__":
    main()
