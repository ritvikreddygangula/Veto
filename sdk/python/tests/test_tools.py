"""protect() and run_tool_calls(): the OpenAI and Anthropic tool loops, guarded."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from fakes import FakeServer, raise_, respond, violation

from veto_guard import Veto
from veto_guard.errors import VetoUnavailable
from veto_guard.tools import arun_tool_calls, protect, run_tool_calls

MakeVeto = Callable[..., Veto]


def _tools(ran: list[Any]) -> dict[str, Callable[..., Any]]:
    def issue_refund(order_id: str, amount: float) -> dict[str, Any]:
        ran.append((order_id, amount))
        return {"refunded": amount}

    async def lookup_order(order_id: str) -> str:
        return f"order {order_id}"

    return {"issue_refund": issue_refund, "lookup_order": lookup_order}


def _openai(name: str, arguments: Any, id: str = "c1") -> dict[str, Any]:
    return {"id": id, "type": "function", "function": {"name": name, "arguments": arguments}}


def _anthropic(name: str, input: Any, id: str = "t1") -> dict[str, Any]:
    return {"type": "tool_use", "id": id, "name": name, "input": input}


def test_protect_returns_guarded_callables_under_the_same_names(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    ran: list[Any] = []
    guarded = protect(make_veto().run("r"), _tools(ran))
    assert set(guarded) == {"issue_refund", "lookup_order"}
    assert guarded["issue_refund"]("A-1", 5.0) == {"refunded": 5.0}
    assert server.check_bodies[0]["tool"] == "issue_refund"
    assert asyncio.run(guarded["lookup_order"]("A-1")) == "order A-1"


def test_openai_allowed_call_gives_a_tool_message(make_veto: MakeVeto, server: FakeServer) -> None:
    ran: list[Any] = []
    call = _openai("issue_refund", json.dumps({"order_id": "A-1", "amount": 5}))
    out = run_tool_calls(make_veto().run("r"), [call], _tools(ran))
    assert out == [{"role": "tool", "tool_call_id": "c1", "content": '{"refunded": 5}'}]
    assert ran == [("A-1", 5)]


def test_openai_blocked_call_explains_itself_and_does_not_run(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    server.checks = [respond("block", violations=[violation(message="Refund too large")])]
    ran: list[Any] = []
    call = _openai("issue_refund", json.dumps({"order_id": "A-1", "amount": 900}))
    [msg] = run_tool_calls(make_veto().run("r"), [call], _tools(ran))
    assert msg["role"] == "tool" and msg["tool_call_id"] == "c1"
    assert "Veto blocked the issue_refund call" in msg["content"]
    assert "Refund too large" in msg["content"]
    assert ran == []


def test_anthropic_shapes_allowed_held_and_error_flag(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    ran: list[Any] = []
    tools = _tools(ran)
    run = make_veto().run("r")
    [ok] = run_tool_calls(
        run, [_anthropic("issue_refund", {"order_id": "A-1", "amount": 5})], tools
    )
    assert ok == {
        "type": "tool_result",
        "tool_use_id": "t1",
        "content": '{"refunded": 5}',
        "is_error": False,
    }
    server.checks = [respond("require_approval", violations=[violation(message="needs a person")])]
    [held] = run_tool_calls(
        run, [_anthropic("issue_refund", {"order_id": "A-1", "amount": 900})], tools
    )
    assert held["is_error"] is True
    assert "holding the issue_refund call for human approval" in held["content"]
    assert ran == [("A-1", 5)]


def test_attribute_style_objects_work_like_dicts(make_veto: MakeVeto) -> None:
    ran: list[Any] = []
    fn = SimpleNamespace(name="issue_refund", arguments='{"order_id": "A-1", "amount": 2}')
    call = SimpleNamespace(id="c9", type="function", function=fn)
    block = SimpleNamespace(
        type="tool_use", id="t9", name="issue_refund", input={"order_id": "B", "amount": 3}
    )
    out = run_tool_calls(make_veto().run("r"), [call, block], _tools(ran))
    assert [m.get("tool_call_id") or m.get("tool_use_id") for m in out] == ["c9", "t9"]
    assert ran == [("A-1", 2), ("B", 3)]


def test_malformed_arguments_are_an_error_result_and_the_loop_goes_on(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    ran: list[Any] = []
    calls = [
        _openai("issue_refund", "{not json", id="a"),
        _openai("issue_refund", "[1, 2]", id="b"),
        _openai("issue_refund", json.dumps({"order_id": "A-1", "amount": 1}), id="c"),
    ]
    out = run_tool_calls(make_veto().run("r"), calls, _tools(ran))
    assert [m["tool_call_id"] for m in out] == ["a", "b", "c"]
    assert "JSON object" in out[0]["content"] and "JSON object" in out[1]["content"]
    assert ran == [("A-1", 1)]
    assert len(server.check_bodies) == 1  # Veto is only asked about calls that can run


def test_unknown_tool_is_an_error_result_without_asking_veto(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    out = run_tool_calls(make_veto().run("r"), [_openai("drop_database", "{}")], _tools([]))
    assert "no tool named drop_database" in out[0]["content"]
    assert server.check_bodies == []


def test_a_tool_that_raises_reports_only_the_exception_type(make_veto: MakeVeto) -> None:
    def explode(order_id: str) -> None:
        raise RuntimeError("db password is hunter2")

    [msg] = run_tool_calls(
        make_veto().run("r"), [_openai("explode", '{"order_id": "A"}')], {"explode": explode}
    )
    assert "RuntimeError" in msg["content"] and "hunter2" not in msg["content"]


def test_wrong_argument_names_are_an_error_result(make_veto: MakeVeto) -> None:
    out = run_tool_calls(make_veto().run("r"), [_openai("issue_refund", '{"nope": 1}')], _tools([]))
    assert "TypeError" in out[0]["content"]


def test_veto_down_in_closed_mode_refuses_the_call_and_does_not_crash(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    server.checks = [raise_(VetoUnavailable("down"))]
    ran: list[Any] = []
    call = _openai("issue_refund", json.dumps({"order_id": "A-1", "amount": 5}))
    [msg] = run_tool_calls(make_veto().run("r"), [call], _tools(ran))
    assert "could not be reached" in msg["content"]
    assert ran == []


def test_non_tool_blocks_are_skipped_and_order_is_kept(make_veto: MakeVeto) -> None:
    blocks = [
        {"type": "text", "text": "I will look that up"},
        _anthropic("issue_refund", {"order_id": "A", "amount": 1}, id="first"),
        _anthropic("issue_refund", {"order_id": "B", "amount": 2}, id="second"),
    ]
    out = run_tool_calls(make_veto().run("r"), blocks, _tools([]))
    assert [m["tool_use_id"] for m in out] == ["first", "second"]


def test_sync_runner_says_so_about_async_tools(make_veto: MakeVeto) -> None:
    [msg] = run_tool_calls(
        make_veto().run("r"), [_openai("lookup_order", '{"order_id": "A"}')], _tools([])
    )
    assert "arun_tool_calls" in msg["content"]


def test_arun_tool_calls_awaits_async_tools_and_runs_sync_ones(make_veto: MakeVeto) -> None:
    ran: list[Any] = []
    calls = [
        _openai("lookup_order", '{"order_id": "A-1"}', id="x"),
        _openai("issue_refund", '{"order_id": "A-1", "amount": 4}', id="y"),
    ]
    out = asyncio.run(arun_tool_calls(make_veto().run("r"), calls, _tools(ran)))
    assert out[0]["content"] == "order A-1"
    assert out[1]["content"] == '{"refunded": 4}'
