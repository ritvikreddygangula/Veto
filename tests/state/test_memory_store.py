import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from veto.engine import Decision, RunState, Violation
from veto.state import CheckInput, ConflictError, Decide, Decided, NotFoundError
from veto.state.memory import MemoryStore

T0 = datetime(2026, 11, 29, tzinfo=UTC)
VERSION = "sha256:000000000000"


def _decided(decision: str = "allow") -> Decided:
    violations = [Violation("p1", "block", "nope", False)] if decision != "allow" else []
    return Decided(Decision(decision, violations, VERSION), latency_us=7)


def _allow(_: RunState) -> Decided:
    return _decided("allow")


def _inp(
    run_id: str = "r1",
    tool: str = "lookup",
    args: dict[str, Any] | None = None,
    key: str | None = None,
    agent_id: str = "agent",
) -> CheckInput:
    return CheckInput(run_id, agent_id, tool, args if args is not None else {}, key)


class FakeClock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        value = self.now
        self.now += timedelta(seconds=1)
        return value


async def test_first_check_creates_run() -> None:
    store = MemoryStore()
    rec, replayed = await store.check(_inp(args={"a": 1}), _allow)
    assert replayed is False
    assert rec.call_id.startswith("call_")
    assert len(rec.call_id) == len("call_") + 26
    assert (rec.run_id, rec.seq, rec.tool, rec.args) == ("r1", 1, "lookup", {"a": 1})
    assert rec.decision == "allow"
    assert rec.status == "allowed"
    assert rec.result == {}
    assert rec.policy_version == VERSION
    assert rec.latency_us == 7
    assert rec.reported_at is None
    view = await store.get_run("r1")
    assert view.agent_id == "agent"
    assert [c.call_id for c in view.calls] == [rec.call_id]


async def test_seq_increments_per_run_and_runs_are_independent() -> None:
    store = MemoryStore()
    a1, _ = await store.check(_inp(run_id="a"), _allow)
    a2, _ = await store.check(_inp(run_id="a"), _allow)
    b1, _ = await store.check(_inp(run_id="b"), _allow)
    assert (a1.seq, a2.seq, b1.seq) == (1, 2, 1)


def _capture(seen: list[RunState], decision: str) -> Decide:
    def decide(state: RunState) -> Decided:
        seen.append(state)
        return _decided(decision)

    return decide


async def test_decide_sees_history_and_attempts() -> None:
    store = MemoryStore()
    seen: list[RunState] = []
    await store.check(_inp(tool="t1"), _capture(seen, "allow"))
    await store.check(_inp(tool="t2"), _capture(seen, "block"))
    await store.check(_inp(tool="t3"), _capture(seen, "allow"))

    assert seen[0].history == [] and seen[0].attempts == []
    assert [h.tool for h in seen[1].history] == ["t1"]
    assert [a.tool for a in seen[1].attempts] == ["t1"]
    assert [h.tool for h in seen[2].history] == ["t1"]
    assert [(a.tool, a.decision) for a in seen[2].attempts] == [
        ("t1", "allow"),
        ("t2", "block"),
    ]
    assert seen[2].run_id == "r1"


async def test_fifty_concurrent_checks_get_contiguous_seq() -> None:
    store = MemoryStore()
    results = await asyncio.gather(*(store.check(_inp(args={"i": i}), _allow) for i in range(50)))
    assert sorted(rec.seq for rec, _ in results) == list(range(1, 51))
    assert len({rec.call_id for rec, _ in results}) == 50
    view = await store.get_run("r1")
    assert [c.seq for c in view.calls] == list(range(1, 51))


async def test_get_run_unknown_is_not_found() -> None:
    with pytest.raises(NotFoundError):
        await MemoryStore().get_run("missing")


async def test_get_run_returns_copies() -> None:
    store = MemoryStore()
    args: dict[str, Any] = {"nested": {"k": 1}}
    rec, _ = await store.check(_inp(args=args), lambda _s: _decided("block"))
    args["nested"]["k"] = 99

    view = await store.get_run("r1")
    view.calls[0].args["nested"]["k"] = 2
    view.calls[0].violations.append(Violation("x", "block", "x", False))
    view.calls[0].result["leak"] = True
    view.calls.clear()

    again = await store.get_run("r1")
    assert len(again.calls) == 1
    assert again.calls[0].args == {"nested": {"k": 1}}
    assert len(again.calls[0].violations) == 1
    assert again.calls[0].result == {}
    assert again.calls[0].call_id == rec.call_id


async def test_agent_id_keeps_first_value() -> None:
    store = MemoryStore()
    await store.check(_inp(agent_id="first"), _allow)
    await store.check(_inp(agent_id="second"), _allow)
    assert (await store.get_run("r1")).agent_id == "first"


async def test_clock_is_used_for_timestamps() -> None:
    store = MemoryStore(clock=FakeClock())
    first, _ = await store.check(_inp(), _allow)
    second, _ = await store.check(_inp(), _allow)
    view = await store.get_run("r1")
    assert view.started_at == T0
    assert first.created_at == T0 + timedelta(seconds=1)
    assert second.created_at == T0 + timedelta(seconds=2)


async def test_ping_and_close_are_noops() -> None:
    store = MemoryStore()
    await store.ping()
    await store.close()


class _CountingDecide:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, _: RunState) -> Decided:
        self.calls += 1
        return _decided("allow")


async def test_idempotent_replay_returns_same_record_without_calling_decide() -> None:
    store = MemoryStore()
    decide = _CountingDecide()
    first, replayed1 = await store.check(_inp(args={"a": 1}, key="k"), decide)
    second, replayed2 = await store.check(_inp(args={"a": 1}, key="k"), decide)
    assert (replayed1, replayed2) == (False, True)
    assert second == first
    assert decide.calls == 1
    assert len((await store.get_run("r1")).calls) == 1


async def test_idempotency_conflict_on_different_args() -> None:
    store = MemoryStore()
    await store.check(_inp(args={"a": 1}, key="k"), _allow)
    with pytest.raises(ConflictError, match="different tool or args"):
        await store.check(_inp(args={"a": 2}, key="k"), _allow)
    with pytest.raises(ConflictError, match="different tool or args"):
        await store.check(_inp(tool="other", args={"a": 1}, key="k"), _allow)
    assert len((await store.get_run("r1")).calls) == 1


async def test_idempotency_key_is_scoped_per_run() -> None:
    store = MemoryStore()
    decide = _CountingDecide()
    a, replayed_a = await store.check(_inp(run_id="a", key="k"), decide)
    b, replayed_b = await store.check(_inp(run_id="b", key="k"), decide)
    assert (replayed_a, replayed_b) == (False, False)
    assert a.call_id != b.call_id
    assert decide.calls == 2
    assert (await store.get_run("a")).calls[0].call_id == a.call_id
    assert (await store.get_run("b")).calls[0].call_id == b.call_id


async def test_concurrent_same_idempotency_key_creates_one_record() -> None:
    store = MemoryStore()
    decide = _CountingDecide()
    # Create every task first so all 20 are scheduled before any completes.
    tasks = [
        asyncio.ensure_future(store.check(_inp(args={"a": 1}, key="k"), decide)) for _ in range(20)
    ]
    results = await asyncio.gather(*tasks)
    assert decide.calls == 1
    assert len({rec.call_id for rec, _ in results}) == 1
    assert sorted(replayed for _, replayed in results) == [False] + [True] * 19
    assert {rec.seq for rec, _ in results} == {1}
    # The next distinct check gets seq 2, so seq advanced exactly once.
    nxt, _ = await store.check(_inp(args={"b": 1}), decide)
    assert nxt.seq == 2
    assert len((await store.get_run("r1")).calls) == 2


async def test_report_result_moves_status() -> None:
    store = MemoryStore(clock=FakeClock())
    ok, _ = await store.check(_inp(args={"n": 1}), _allow)
    bad, _ = await store.check(_inp(args={"n": 2}), _allow)

    await store.report_result(ok.call_id, "succeeded", {"id": 5})
    await store.report_result(bad.call_id, "failed", {"error": "boom"})

    calls = {c.call_id: c for c in (await store.get_run("r1")).calls}
    assert calls[ok.call_id].status == "succeeded"
    assert calls[ok.call_id].result == {"id": 5}
    assert calls[ok.call_id].reported_at is not None
    assert calls[ok.call_id].reported_at > calls[ok.call_id].created_at
    assert calls[bad.call_id].status == "failed"
    assert calls[bad.call_id].result == {"error": "boom"}


async def test_reported_result_reaches_history() -> None:
    store = MemoryStore()
    seen: list[RunState] = []
    rec, _ = await store.check(_inp(tool="t1"), _allow)
    await store.report_result(rec.call_id, "succeeded", {"ok": True})
    await store.check(_inp(tool="t2"), _capture(seen, "allow"))
    assert [(h.tool, h.status, h.result) for h in seen[0].history] == [
        ("t1", "succeeded", {"ok": True})
    ]


async def test_report_unknown_call_is_not_found() -> None:
    with pytest.raises(NotFoundError):
        await MemoryStore().report_result("call_missing", "succeeded", {})


async def test_report_blocked_call_conflicts() -> None:
    store = MemoryStore()
    blocked, _ = await store.check(_inp(), lambda _s: _decided("block"))
    pending, _ = await store.check(_inp(), lambda _s: _decided("require_approval"))
    for call in (blocked, pending):
        with pytest.raises(ConflictError, match="call was not allowed"):
            await store.report_result(call.call_id, "succeeded", {})
    assert [c.status for c in (await store.get_run("r1")).calls] == [
        "blocked",
        "pending_approval",
    ]


async def test_report_twice_conflicts() -> None:
    store = MemoryStore()
    rec, _ = await store.check(_inp(), _allow)
    await store.report_result(rec.call_id, "succeeded", {"v": 1})
    with pytest.raises(ConflictError, match="result already reported"):
        await store.report_result(rec.call_id, "failed", {"v": 2})
    call = (await store.get_run("r1")).calls[0]
    assert (call.status, call.result) == ("succeeded", {"v": 1})


async def test_concurrent_reports_one_wins() -> None:
    store = MemoryStore()
    rec, _ = await store.check(_inp(), _allow)
    # Create every task first so all 10 are scheduled before any completes.
    tasks = [
        asyncio.ensure_future(store.report_result(rec.call_id, "succeeded", {"winner": i}))
        for i in range(10)
    ]
    outcomes = await asyncio.gather(*tasks, return_exceptions=True)
    conflicts = [o for o in outcomes if isinstance(o, ConflictError)]
    assert len(conflicts) == 9
    assert sum(o is None for o in outcomes) == 1
    winner = outcomes.index(None)
    call = (await store.get_run("r1")).calls[0]
    assert call.result == {"winner": winner}
    assert call.status == "succeeded"


async def test_failed_decide_leaves_no_run_behind() -> None:
    store = MemoryStore()

    def boom(_: RunState) -> Decided:
        raise RuntimeError("engine blew up")

    with pytest.raises(RuntimeError):
        await store.check(_inp(agent_id="a1"), boom)
    with pytest.raises(NotFoundError):
        await store.get_run("r1")
    record, _ = await store.check(_inp(agent_id="a2"), _allow)
    assert record.seq == 1
    assert (await store.get_run("r1")).agent_id == "a2"


async def test_idempotency_treats_bool_and_int_as_different() -> None:
    store = MemoryStore()
    await store.check(_inp(args={"flag": 1}, key="k"), _allow)
    with pytest.raises(ConflictError):
        await store.check(_inp(args={"flag": True}, key="k"), _allow)


async def test_idempotency_treats_1_and_1_0_as_equal() -> None:
    store = MemoryStore()
    first, _ = await store.check(_inp(args={"amount": 1}, key="k"), _allow)
    again, replayed = await store.check(_inp(args={"amount": 1.0}, key="k"), _allow)
    assert replayed
    assert again.call_id == first.call_id


async def test_check_does_not_copy_history_per_call() -> None:
    """Checks must stay cheap as a run grows: no deep copy of every stored record."""
    import copy
    from unittest import mock

    store = MemoryStore()
    for i in range(50):
        await store.check(_inp(args={"i": i, "blob": list(range(20))}), _allow)
    with mock.patch.object(copy, "deepcopy", wraps=copy.deepcopy) as spy:
        await store.check(_inp(args={"i": 999}), _allow)
    assert spy.call_count <= 4
