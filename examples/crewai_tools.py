"""Guard CrewAI tools. Needs `pip install crewai veto-guard[crewai]` and a running server.

    uv run python examples/crewai_tools.py

The tools are called directly, as a crew's agent would call them, so no model key is needed.
Hand `tools` to `Agent(..., tools=tools)` in a real crew.
"""

from __future__ import annotations

import os

from crewai.tools import BaseTool
from pydantic import BaseModel
from veto_guard import Veto
from veto_guard.crewai import protect_tools

URL = os.environ.get("VETO_URL", "http://127.0.0.1:8080")


class LookupArgs(BaseModel):
    order_id: str


class RefundArgs(BaseModel):
    order_id: str
    amount: float


class LookupOrder(BaseTool):
    name: str = "lookup_order"
    description: str = "Fetch an order."
    args_schema: type[BaseModel] = LookupArgs

    def _run(self, order_id: str) -> str:
        return f"order {order_id}: total 150.0"


class IssueRefund(BaseTool):
    name: str = "issue_refund"
    description: str = "Refund part of an order."
    args_schema: type[BaseModel] = RefundArgs

    def _run(self, order_id: str, amount: float) -> str:
        return f"refunded {amount}"


def main() -> None:
    with Veto(URL, agent_id="crewai-demo", timeout=2.0) as veto:
        lookup, refund = protect_tools(veto.start_run(), [LookupOrder(), IssueRefund()])
        print("allowed:", lookup.run(order_id="A-1"), "\n")
        print("held:", refund.run(order_id="A-1", amount=150), "\n")
        print("blocked:", refund.run(order_id="Z-9", amount=900))


if __name__ == "__main__":
    main()
