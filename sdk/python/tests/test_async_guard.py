"""run.guard on async functions: same checks, same reports, the loop stays free."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable
from typing import Any

import pytest
from fakes import FakeServer, respond, status_response, violation

from veto_guard import ApprovalRequired, Veto, VetoBlocked

MakeVeto = Callable[..., Veto]


def _reports(server: FakeServer) -> list[dict[str, Any]]:
    return server.bodies("/v1/calls/call_1/result")


def test_guarded_async_tool_is_still_a_coroutine_function(make_veto: MakeVeto) -> None:
    run = make_veto().run("r")

    @run.guard
    async def tool(x: int) -> int:
        return x

    assert inspect.iscoroutinefunction(tool)
    assert tool.__name__ == "tool"


def test_allowed_async_tool_runs_and_is_reported(make_veto: MakeVeto, server: FakeServer) -> None:
    run = make_veto().run("r")

    @run.guard
    async def lookup_order(order_id: str) -> dict[str, str]:
        await asyncio.sleep(0)
        return {"order_id": order_id}

    assert asyncio.run(lookup_order("A-1")) == {"order_id": "A-1"}
    assert server.check_bodies[0]["tool"] == "lookup_order"
    assert server.check_bodies[0]["args"] == {"order_id": "A-1"}
    assert _reports(server)[0]["status"] == "succeeded"


def test_blocked_async_tool_never_runs(make_veto: MakeVeto, server: FakeServer) -> None:
    server.checks = [respond("block", violations=[violation(message="too big")])]
    ran: list[int] = []
    run = make_veto().run("r")

    @run.guard
    async def refund(amount: int) -> None:
        ran.append(amount)

    with pytest.raises(VetoBlocked):
        asyncio.run(refund(900))
    assert ran == []
    assert _reports(server) == []


def test_held_async_tool_raises_approval_required(make_veto: MakeVeto, server: FakeServer) -> None:
    server.checks = [respond("require_approval", violations=[violation(message="needs a person")])]
    run = make_veto().run("r")

    @run.guard
    async def refund(amount: int) -> None: ...

    with pytest.raises(ApprovalRequired):
        asyncio.run(refund(900))


def test_async_wait_for_approval_runs_after_approval(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    server.checks = [respond("require_approval", violations=[violation()])]
    server.statuses = [status_response("pending_approval"), status_response("approved")]
    run = make_veto().run("r")

    @run.guard(wait_for_approval=5)
    async def refund(amount: int) -> str:
        return "done"

    assert asyncio.run(refund(900)) == "done"
    assert _reports(server)[0]["status"] == "succeeded"


def test_async_tool_exception_is_reported_failed_and_raised(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    run = make_veto().run("r")

    @run.guard
    async def boom() -> None:
        raise ValueError("secret detail")

    with pytest.raises(ValueError):
        asyncio.run(boom())
    assert _reports(server)[0] == {"status": "failed", "result": {"error": "ValueError"}}


def test_cancelled_async_tool_is_reported_failed_and_still_cancelled(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    run = make_veto().run("r")
    started = asyncio.Event

    @run.guard
    async def slow() -> None:
        await asyncio.sleep(30)

    async def go() -> None:
        task = asyncio.create_task(slow())
        for _ in range(50):  # let the check finish and the tool start
            await asyncio.sleep(0.01)
            if server.check_bodies:
                break
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    del started
    asyncio.run(go())
    assert _reports(server)[0] == {"status": "failed", "result": {"error": "CancelledError"}}


def test_concurrent_async_calls_each_get_a_check(make_veto: MakeVeto, server: FakeServer) -> None:
    run = make_veto().run("r")

    @run.guard
    async def tool(n: int) -> int:
        await asyncio.sleep(0.01)
        return n

    async def go() -> list[int]:
        return list(await asyncio.gather(*(tool(n) for n in range(5))))

    assert asyncio.run(go()) == [0, 1, 2, 3, 4]
    assert len(server.check_bodies) == 5
