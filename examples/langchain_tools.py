"""Guard LangChain / LangGraph tools with one call. No API key: the tools are invoked the way an
agent's tool node would invoke them.

Start a server (`uv run veto serve`), then:

    uv run python examples/langchain_tools.py

Needs `pip install langchain-core veto-guard[langchain]`. In an agent, pass `tools` to
`create_react_agent(model, tools)` or `ToolNode(tools)`; LangGraph uses the same tool objects.
"""

from __future__ import annotations

import os
from typing import Any

from langchain_core.tools import tool
from veto_guard import Veto
from veto_guard.langchain import protect_tools

URL = os.environ.get("VETO_URL", "http://127.0.0.1:8080")


@tool
def lookup_order(order_id: str) -> dict[str, Any]:
    """Fetch an order."""
    return {"order_id": order_id, "total": 150.0}


@tool
def issue_refund(order_id: str, amount: float) -> str:
    """Refund part of an order."""
    return f"refunded {amount}"


def main() -> None:
    with Veto(URL, agent_id="langchain-demo", timeout=2.0) as veto:
        lookup, refund = protect_tools(veto.start_run(), [lookup_order, issue_refund])
        print("allowed:", lookup.invoke({"order_id": "A-1"}), "\n")
        print("held:", refund.invoke({"order_id": "A-1", "amount": 150}), "\n")
        print("blocked:", refund.invoke({"order_id": "Z-9", "amount": 900}))


if __name__ == "__main__":
    main()
