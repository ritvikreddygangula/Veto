"""veto_guard.langchain against the real langchain-core StructuredTool."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from fakes import FakeServer, respond, violation

pytest.importorskip("langchain_core")

from langchain_core.tools import StructuredTool

from veto_guard import Veto, VetoBlocked
from veto_guard.langchain import protect_tools

MakeVeto = Callable[..., Veto]


def _refund_tool(ran: list[Any]) -> StructuredTool:
    def issue_refund(order_id: str, amount: float) -> str:
        """Refund part of an order."""
        ran.append((order_id, amount))
        return f"refunded {amount}"

    async def aissue_refund(order_id: str, amount: float) -> str:
        ran.append((order_id, amount))
        return f"refunded {amount}"

    return StructuredTool.from_function(
        func=issue_refund, coroutine=aissue_refund, name="issue_refund"
    )


def test_name_description_and_schema_are_kept(make_veto: MakeVeto) -> None:
    original = _refund_tool([])
    [wrapped] = protect_tools(make_veto().run("r"), [original])
    assert wrapped.name == "issue_refund"
    assert wrapped.description == original.description
    assert wrapped.args == original.args


def test_allowed_call_runs_the_original_and_checks_flattened_args(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    ran: list[Any] = []
    [wrapped] = protect_tools(make_veto().run("r"), [_refund_tool(ran)])
    assert wrapped.invoke({"order_id": "A-1", "amount": 5}) == "refunded 5.0"
    assert ran == [("A-1", 5.0)]
    assert server.check_bodies[0]["tool"] == "issue_refund"
    assert server.check_bodies[0]["args"] == {"order_id": "A-1", "amount": 5.0}


def test_blocked_call_returns_the_model_text_and_does_not_run(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    server.checks = [respond("block", violations=[violation(message="Refund too large")])]
    ran: list[Any] = []
    [wrapped] = protect_tools(make_veto().run("r"), [_refund_tool(ran)])
    text = wrapped.invoke({"order_id": "A-1", "amount": 900})
    assert "Veto blocked the issue_refund call" in text and "Refund too large" in text
    assert ran == []


def test_held_call_returns_the_model_text(make_veto: MakeVeto, server: FakeServer) -> None:
    server.checks = [respond("require_approval", violations=[violation(message="needs a person")])]
    [wrapped] = protect_tools(make_veto().run("r"), [_refund_tool([])])
    text = wrapped.invoke({"order_id": "A-1", "amount": 150})
    assert "holding the issue_refund call for human approval" in text


def test_raise_on_block_lets_the_exception_through(make_veto: MakeVeto, server: FakeServer) -> None:
    server.checks = [respond("block", violations=[violation()])]
    [wrapped] = protect_tools(make_veto().run("r"), [_refund_tool([])], raise_on_block=True)
    with pytest.raises(VetoBlocked):
        wrapped.invoke({"order_id": "A-1", "amount": 900})


def test_async_path_is_guarded(make_veto: MakeVeto, server: FakeServer) -> None:
    ran: list[Any] = []
    [wrapped] = protect_tools(make_veto().run("r"), [_refund_tool(ran)])
    assert asyncio.run(wrapped.ainvoke({"order_id": "B", "amount": 2})) == "refunded 2.0"
    assert len(server.check_bodies) == 1
    server.checks = [respond("block", violations=[violation()])]
    text = asyncio.run(wrapped.ainvoke({"order_id": "B", "amount": 2}))
    assert "Veto blocked" in text and ran == [("B", 2.0)]


def test_langgraph_toolnode_runs_the_guarded_tools(make_veto: MakeVeto, server: FakeServer) -> None:
    pytest.importorskip("langgraph")
    from langchain_core.messages import AIMessage
    from langgraph.graph import START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode

    ran: list[Any] = []
    node = ToolNode(protect_tools(make_veto().run("r"), [_refund_tool(ran)]))
    graph = StateGraph(MessagesState).add_node("tools", node).add_edge(START, "tools").compile()

    def ask(amount: float) -> str:
        call = {"name": "issue_refund", "args": {"order_id": "A-1", "amount": amount}, "id": "x"}
        result = graph.invoke({"messages": [AIMessage(content="", tool_calls=[call])]})
        return str(result["messages"][-1].content)

    assert ask(5) == "refunded 5.0"
    server.checks = [respond("block", violations=[violation(message="Refund too large")])]
    assert "Veto blocked the issue_refund call" in ask(900)
    assert ran == [("A-1", 5.0)]
