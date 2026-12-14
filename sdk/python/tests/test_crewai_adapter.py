"""veto_guard.crewai against a fake crewai.tools.BaseTool (the real package is very large).

The fake follows CrewAI's documented tool contract: `name`, `description`, `args_schema`,
a public `run(**kwargs)` that calls `_run(**kwargs)`. This is NOT a test against real CrewAI.
"""

from __future__ import annotations

import sys
import types
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fakes import FakeServer, respond, violation

from veto_guard import Veto, VetoBlocked

MakeVeto = Callable[..., Veto]


class FakeBaseTool:
    name: str = ""
    description: str = ""
    args_schema: Any = None

    def __init__(self, **fields: Any) -> None:  # pydantic-style, like the real BaseTool
        for key, value in fields.items():
            setattr(self, key, value)

    def run(self, **kwargs: Any) -> Any:
        return self._run(**kwargs)

    def _run(self, **kwargs: Any) -> Any:
        raise NotImplementedError


@pytest.fixture
def crewai(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    pkg, tools = types.ModuleType("crewai"), types.ModuleType("crewai.tools")
    tools.BaseTool = FakeBaseTool  # type: ignore[attr-defined]
    pkg.tools = tools  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "crewai", pkg)
    monkeypatch.setitem(sys.modules, "crewai.tools", tools)
    yield


class RefundTool(FakeBaseTool):
    name = "issue_refund"
    description = "Refund part of an order."
    args_schema = object()

    def __init__(self, ran: list[Any]) -> None:
        super().__init__()
        self.ran = ran

    def _run(self, order_id: str, amount: float) -> str:
        self.ran.append((order_id, amount))
        return f"refunded {amount}"


def test_without_crewai_installed_the_error_says_what_to_install(
    make_veto: MakeVeto, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "crewai", None)
    monkeypatch.setitem(sys.modules, "crewai.tools", None)
    from veto_guard.crewai import protect_tools

    with pytest.raises(ImportError, match=r"veto-guard\[crewai\]"):
        protect_tools(make_veto().run("r"), [RefundTool([])])


def test_metadata_is_kept_and_the_result_is_a_crewai_tool(
    make_veto: MakeVeto, crewai: None
) -> None:
    from veto_guard.crewai import protect_tools

    original = RefundTool([])
    [wrapped] = protect_tools(make_veto().run("r"), [original])
    assert isinstance(wrapped, FakeBaseTool)
    assert (wrapped.name, wrapped.description) == (original.name, original.description)
    assert wrapped.args_schema is original.args_schema


def test_allowed_call_runs_the_original_and_checks_the_args(
    make_veto: MakeVeto, server: FakeServer, crewai: None
) -> None:
    from veto_guard.crewai import protect_tools

    ran: list[Any] = []
    [wrapped] = protect_tools(make_veto().run("r"), [RefundTool(ran)])
    assert wrapped.run(order_id="A-1", amount=5) == "refunded 5"
    assert ran == [("A-1", 5)]
    assert server.check_bodies[0]["tool"] == "issue_refund"
    assert server.check_bodies[0]["args"] == {"order_id": "A-1", "amount": 5}


def test_blocked_and_held_calls_return_the_model_text(
    make_veto: MakeVeto, server: FakeServer, crewai: None
) -> None:
    from veto_guard.crewai import protect_tools

    ran: list[Any] = []
    [wrapped] = protect_tools(make_veto().run("r"), [RefundTool(ran)])
    server.checks = [respond("block", violations=[violation(message="Refund too large")])]
    assert "Veto blocked the issue_refund call" in wrapped.run(order_id="A", amount=900)
    server.checks = [respond("require_approval", violations=[violation(message="needs a person")])]
    assert "holding the issue_refund call for human approval" in wrapped.run(order_id="A", amount=9)
    assert ran == []


def test_raise_on_block_lets_the_exception_through(
    make_veto: MakeVeto, server: FakeServer, crewai: None
) -> None:
    from veto_guard.crewai import protect_tools

    server.checks = [respond("block", violations=[violation()])]
    [wrapped] = protect_tools(make_veto().run("r"), [RefundTool([])], raise_on_block=True)
    with pytest.raises(VetoBlocked):
        wrapped.run(order_id="A", amount=900)
