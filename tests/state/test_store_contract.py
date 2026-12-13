"""The store contract: the same behavior tests run against every store (spec section 17)."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from veto.engine import Decision, RunState, Violation
from veto.state import (
    AutoActivation,
    AutoSetting,
    CheckInput,
    ConflictError,
    Decide,
    Decided,
    NotFoundError,
    Store,
    Suggestion,
    json_equal,
)

StoreFactory = Callable[..., Awaitable[Store]]

# Microsecond precision and tz-aware UTC, so Postgres timestamptz round-trips it exactly.
T0 = datetime(2026, 11, 29, 12, 30, 45, 123456, tzinfo=UTC)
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


def _capture(seen: list[RunState], decision: str) -> Decide:
    def decide(state: RunState) -> Decided:
        seen.append(state)
        return _decided(decision)

    return decide


class _CountingDecide:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, _: RunState) -> Decided:
        self.calls += 1
        return _decided("allow")


async def test_first_check_creates_run(make_store: StoreFactory) -> None:
    store = await make_store()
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


async def test_seq_increments_per_run_and_runs_are_independent(make_store: StoreFactory) -> None:
    store = await make_store()
    a1, _ = await store.check(_inp(run_id="a"), _allow)
    a2, _ = await store.check(_inp(run_id="a"), _allow)
    b1, _ = await store.check(_inp(run_id="b"), _allow)
    assert (a1.seq, a2.seq, b1.seq) == (1, 2, 1)


async def test_decide_sees_history_and_attempts(make_store: StoreFactory) -> None:
    store = await make_store()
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


async def test_fifty_concurrent_checks_get_contiguous_seq(make_store: StoreFactory) -> None:
    store = await make_store()
    results = await asyncio.gather(*(store.check(_inp(args={"i": i}), _allow) for i in range(50)))
    # Seq is exactly 1..50: no gaps, no duplicates.
    assert sorted(rec.seq for rec, _ in results) == list(range(1, 51))
    assert len({rec.call_id for rec, _ in results}) == 50
    assert not any(replayed for _, replayed in results)
    view = await store.get_run("r1")
    # No lost records: every check is stored once, in seq order.
    assert len(view.calls) == 50
    assert [c.seq for c in view.calls] == list(range(1, 51))
    assert sorted(c.args["i"] for c in view.calls) == list(range(50))
    assert {c.call_id: c.seq for c in view.calls} == {rec.call_id: rec.seq for rec, _ in results}


async def test_get_run_unknown_is_not_found(make_store: StoreFactory) -> None:
    store = await make_store()
    with pytest.raises(NotFoundError):
        await store.get_run("missing")


async def test_agent_id_keeps_first_value(make_store: StoreFactory) -> None:
    store = await make_store()
    await store.check(_inp(agent_id="first"), _allow)
    await store.check(_inp(agent_id="second"), _allow)
    assert (await store.get_run("r1")).agent_id == "first"


async def test_clock_is_used_for_timestamps(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    first, _ = await store.check(_inp(), _allow)
    second, _ = await store.check(_inp(), _allow)
    view = await store.get_run("r1")
    assert view.started_at == T0
    assert first.created_at == T0 + timedelta(seconds=1)
    assert second.created_at == T0 + timedelta(seconds=2)
    assert [c.created_at for c in view.calls] == [first.created_at, second.created_at]


async def test_idempotent_replay_returns_same_record_without_calling_decide(
    make_store: StoreFactory,
) -> None:
    store = await make_store()
    decide = _CountingDecide()
    first, replayed1 = await store.check(_inp(args={"a": 1}, key="k"), decide)
    second, replayed2 = await store.check(_inp(args={"a": 1}, key="k"), decide)
    assert (replayed1, replayed2) == (False, True)
    assert second == first
    assert decide.calls == 1
    assert len((await store.get_run("r1")).calls) == 1


async def test_idempotency_conflict_on_different_args(make_store: StoreFactory) -> None:
    store = await make_store()
    await store.check(_inp(args={"a": 1}, key="k"), _allow)
    with pytest.raises(ConflictError, match="different tool or args"):
        await store.check(_inp(args={"a": 2}, key="k"), _allow)
    with pytest.raises(ConflictError, match="different tool or args"):
        await store.check(_inp(tool="other", args={"a": 1}, key="k"), _allow)
    assert len((await store.get_run("r1")).calls) == 1


async def test_idempotency_key_is_scoped_per_run(make_store: StoreFactory) -> None:
    store = await make_store()
    decide = _CountingDecide()
    a, replayed_a = await store.check(_inp(run_id="a", key="k"), decide)
    b, replayed_b = await store.check(_inp(run_id="b", key="k"), decide)
    assert (replayed_a, replayed_b) == (False, False)
    assert a.call_id != b.call_id
    assert decide.calls == 2
    assert (await store.get_run("a")).calls[0].call_id == a.call_id
    assert (await store.get_run("b")).calls[0].call_id == b.call_id


async def test_concurrent_same_idempotency_key_creates_one_record(
    make_store: StoreFactory,
) -> None:
    store = await make_store()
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


async def test_report_result_moves_status(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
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


async def test_get_run_shows_reported_results(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    rec, _ = await store.check(_inp(), _allow)
    untouched, _ = await store.check(_inp(), _allow)
    await store.report_result(rec.call_id, "succeeded", {"id": 5, "rows": [1, 2]})

    view = await store.get_run("r1")
    assert view.started_at == T0
    reported, other = view.calls
    assert reported.call_id == rec.call_id
    assert (reported.status, reported.result) == ("succeeded", {"id": 5, "rows": [1, 2]})
    assert reported.created_at == T0 + timedelta(seconds=1)
    assert reported.reported_at == T0 + timedelta(seconds=3)
    assert other.call_id == untouched.call_id
    assert (other.status, other.result, other.reported_at) == ("allowed", {}, None)


async def test_reported_result_reaches_history(make_store: StoreFactory) -> None:
    store = await make_store()
    seen: list[RunState] = []
    rec, _ = await store.check(_inp(tool="t1"), _allow)
    await store.report_result(rec.call_id, "succeeded", {"ok": True})
    await store.check(_inp(tool="t2"), _capture(seen, "allow"))
    assert [(h.tool, h.status, h.result) for h in seen[0].history] == [
        ("t1", "succeeded", {"ok": True})
    ]


async def test_report_unknown_call_is_not_found(make_store: StoreFactory) -> None:
    store = await make_store()
    with pytest.raises(NotFoundError):
        await store.report_result("call_missing", "succeeded", {})


async def test_report_blocked_call_conflicts(make_store: StoreFactory) -> None:
    store = await make_store()
    blocked, _ = await store.check(_inp(), lambda _s: _decided("block"))
    pending, _ = await store.check(_inp(), lambda _s: _decided("require_approval"))
    for call in (blocked, pending):
        with pytest.raises(ConflictError, match="call was not allowed"):
            await store.report_result(call.call_id, "succeeded", {})
    assert [c.status for c in (await store.get_run("r1")).calls] == [
        "blocked",
        "pending_approval",
    ]


async def test_report_twice_conflicts(make_store: StoreFactory) -> None:
    store = await make_store()
    rec, _ = await store.check(_inp(), _allow)
    await store.report_result(rec.call_id, "succeeded", {"v": 1})
    with pytest.raises(ConflictError, match="result already reported"):
        await store.report_result(rec.call_id, "failed", {"v": 2})
    call = (await store.get_run("r1")).calls[0]
    assert (call.status, call.result) == ("succeeded", {"v": 1})


async def test_concurrent_reports_one_wins(make_store: StoreFactory) -> None:
    store = await make_store()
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


async def test_failed_decide_leaves_no_run_behind(make_store: StoreFactory) -> None:
    store = await make_store()

    def boom(_: RunState) -> Decided:
        raise RuntimeError("engine blew up")

    with pytest.raises(RuntimeError):
        await store.check(_inp(agent_id="a1"), boom)
    with pytest.raises(NotFoundError):
        await store.get_run("r1")
    record, _ = await store.check(_inp(agent_id="a2"), _allow)
    assert record.seq == 1
    assert (await store.get_run("r1")).agent_id == "a2"


async def test_idempotency_treats_bool_and_int_as_different(make_store: StoreFactory) -> None:
    store = await make_store()
    await store.check(_inp(args={"flag": 1}, key="k"), _allow)
    with pytest.raises(ConflictError):
        await store.check(_inp(args={"flag": True}, key="k"), _allow)


async def test_idempotency_treats_1_and_1_0_as_equal(make_store: StoreFactory) -> None:
    store = await make_store()
    first, _ = await store.check(_inp(args={"amount": 1}, key="k"), _allow)
    again, replayed = await store.check(_inp(args={"amount": 1.0}, key="k"), _allow)
    assert replayed
    assert again.call_id == first.call_id


async def test_args_round_trip(make_store: StoreFactory) -> None:
    store = await make_store()
    args: dict[str, Any] = {
        "zeta": 1,
        "alpha": {"nested": {"deep": [1, 2.5, {"x": None}]}, "flag": True},
        "items": [{"id": 1}, {"id": 2, "tags": ["a", "b"]}, []],
        "text": "héllo wörld, 日本語, emoji \U0001f600",
        "big": 1e20,
        "neg": -42,
        "frac": 0.125,
        "empty": {},
    }
    rec, _ = await store.check(_inp(args=args), _allow)
    assert json_equal(rec.args, args)
    stored = (await store.get_run("r1")).calls[0]
    assert json_equal(stored.args, args)


async def test_violations_round_trip(make_store: StoreFactory) -> None:
    store = await make_store()
    violations = [
        Violation("no_refund_twice", "block", "refund already issued", False),
        Violation("broken_rule", "block", "rule errored: ünïcode", True),
    ]

    def block(_: RunState) -> Decided:
        return Decided(Decision("block", list(violations), VERSION), latency_us=3)

    rec, _ = await store.check(_inp(), block)
    assert rec.violations == violations
    stored = (await store.get_run("r1")).calls[0]
    assert stored.decision == "block"
    assert stored.status == "blocked"
    assert stored.violations == violations
    assert all(isinstance(v, Violation) for v in stored.violations)


@pytest.mark.parametrize("value", [1e23, 3.0000000000000004e17, 1.2345678901234567e18, -0.0])
async def test_idempotent_retry_with_large_floats_replays(
    make_store: StoreFactory, value: float
) -> None:
    # jsonb stores these as exact decimals that may load back as ints; a retry must still
    # be recognized as the same call, not a conflict.
    store = await make_store()
    first, _ = await store.check(_inp(args={"amount": value}, key="k"), _allow)
    again, replayed = await store.check(_inp(args={"amount": value}, key="k"), _allow)
    assert replayed is True
    assert again.call_id == first.call_id


# --- approvals ---


async def _pending(store: Store, run_id: str = "r1", args: dict[str, Any] | None = None) -> str:
    rec, _ = await store.check(
        _inp(run_id=run_id, tool="issue_refund", args=args or {"amount": 250}),
        lambda _s: _decided("require_approval"),
    )
    assert rec.status == "pending_approval"
    return rec.call_id


async def test_approve_pending_call(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    call_id = await _pending(store)
    rec = await store.decide_approval(call_id, "approved", "dana", "looks fine")
    assert (rec.status, rec.decision) == ("approved", "require_approval")
    assert (rec.reviewer, rec.review_reason) == ("dana", "looks fine")
    assert rec.reviewed_at is not None and rec.reviewed_at > rec.created_at
    stored = (await store.get_run("r1")).calls[0]
    assert stored == rec
    assert await store.get_call(call_id) == rec


async def test_deny_pending_call_keeps_it_out_of_history(make_store: StoreFactory) -> None:
    store = await make_store()
    call_id = await _pending(store)
    rec = await store.decide_approval(call_id, "denied", "dana", "not damaged")
    assert (rec.status, rec.review_reason) == ("denied", "not damaged")
    seen: list[RunState] = []
    await store.check(_inp(), _capture(seen, "allow"))
    assert seen[0].history == []
    assert [a.decision for a in seen[0].attempts] == ["require_approval"]


async def test_approved_call_joins_history(make_store: StoreFactory) -> None:
    store = await make_store()
    call_id = await _pending(store)
    await store.decide_approval(call_id, "approved", "dana", "")
    seen: list[RunState] = []
    await store.check(_inp(), _capture(seen, "allow"))
    assert [(h.call_id, h.status) for h in seen[0].history] == [(call_id, "approved")]


async def test_approval_is_bound_to_one_call(make_store: StoreFactory) -> None:
    store = await make_store()
    first = await _pending(store)
    second = await _pending(store)  # the same tool and args again
    await store.decide_approval(first, "approved", "dana", "")
    assert (await store.get_call(second)).status == "pending_approval"
    seen: list[RunState] = []
    await store.check(_inp(), _capture(seen, "allow"))
    assert [h.call_id for h in seen[0].history] == [first]


async def test_deciding_twice_conflicts(make_store: StoreFactory) -> None:
    store = await make_store()
    call_id = await _pending(store)
    await store.decide_approval(call_id, "approved", "dana", "")
    for outcome in ("approved", "denied"):
        with pytest.raises(ConflictError, match="not pending approval"):
            await store.decide_approval(call_id, outcome, "eli", "")  # type: ignore[arg-type]
    assert (await store.get_call(call_id)).reviewer == "dana"


async def test_only_pending_calls_can_be_decided(make_store: StoreFactory) -> None:
    store = await make_store()
    blocked, _ = await store.check(_inp(), lambda _s: _decided("block"))
    allowed, _ = await store.check(_inp(), _allow)
    done, _ = await store.check(_inp(), _allow)
    await store.report_result(done.call_id, "succeeded", {})
    for call in (blocked, allowed, done):
        with pytest.raises(ConflictError, match="not pending approval"):
            await store.decide_approval(call.call_id, "approved", "dana", "")
    assert [c.status for c in (await store.get_run("r1")).calls] == [
        "blocked",
        "allowed",
        "succeeded",
    ]


async def test_decide_unknown_call_is_not_found(make_store: StoreFactory) -> None:
    store = await make_store()
    with pytest.raises(NotFoundError):
        await store.decide_approval("call_missing", "approved", "dana", "")


async def test_concurrent_decisions_one_wins(make_store: StoreFactory) -> None:
    store = await make_store()
    call_id = await _pending(store)
    results = await asyncio.gather(
        store.decide_approval(call_id, "approved", "dana", ""),
        store.decide_approval(call_id, "denied", "eli", ""),
        return_exceptions=True,
    )
    winners = [r for r in results if not isinstance(r, BaseException)]
    losers = [r for r in results if isinstance(r, ConflictError)]
    assert len(winners) == 1 and len(losers) == 1
    assert (await store.get_call(call_id)).status == winners[0].status  # type: ignore[union-attr]


async def test_approved_call_can_report_a_result_once(make_store: StoreFactory) -> None:
    store = await make_store()
    call_id = await _pending(store)
    await store.decide_approval(call_id, "approved", "dana", "")
    await store.report_result(call_id, "succeeded", {"refund_id": "R1"})
    rec = await store.get_call(call_id)
    assert (rec.status, rec.result, rec.reviewer) == ("succeeded", {"refund_id": "R1"}, "dana")
    with pytest.raises(ConflictError, match="result already reported"):
        await store.report_result(call_id, "failed", {})


async def test_denied_call_cannot_report_a_result(make_store: StoreFactory) -> None:
    store = await make_store()
    call_id = await _pending(store)
    await store.decide_approval(call_id, "denied", "dana", "")
    with pytest.raises(ConflictError, match="call was not allowed"):
        await store.report_result(call_id, "succeeded", {})


async def test_list_pending_is_oldest_first_and_limited(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    first = await _pending(store, run_id="a", args={"n": 1})
    await store.check(_inp(run_id="a"), lambda _s: _decided("block"))
    second = await _pending(store, run_id="b", args={"n": 2})
    decided = await _pending(store, run_id="b", args={"n": 3})
    third = await _pending(store, run_id="a", args={"n": 4})
    await store.decide_approval(decided, "approved", "dana", "")
    assert [c.call_id for c in await store.list_pending()] == [first, second, third]
    assert [c.call_id for c in await store.list_pending(limit=2)] == [first, second]


async def test_get_call_unknown_is_not_found(make_store: StoreFactory) -> None:
    store = await make_store()
    with pytest.raises(NotFoundError):
        await store.get_call("call_missing")


# --- reading every stored call ---


async def test_list_calls_spans_runs_oldest_first(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    a1, _ = await store.check(_inp(run_id="a", tool="t1"), _allow)
    b1, _ = await store.check(_inp(run_id="b", tool="t2"), _allow)
    a2, _ = await store.check(_inp(run_id="a", tool="t3"), lambda _s: _decided("block"))
    calls = await store.list_calls()
    assert [c.call_id for c in calls] == [a1.call_id, b1.call_id, a2.call_id]
    assert [(c.run_id, c.seq, c.tool) for c in calls] == [
        ("a", 1, "t1"),
        ("b", 1, "t2"),
        ("a", 2, "t3"),
    ]
    assert calls[2].decision == "block" and calls[2].violations[0].policy_id == "p1"


async def test_list_calls_limit_keeps_the_oldest(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    first, _ = await store.check(_inp(args={"n": 1}), _allow)
    await store.check(_inp(args={"n": 2}), _allow)
    assert [c.call_id for c in await store.list_calls(limit=1)] == [first.call_id]


async def test_list_calls_empty(make_store: StoreFactory) -> None:
    store = await make_store()
    assert await store.list_calls() == []


async def test_list_calls_shows_reviews_and_results(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    call_id = await _pending(store)
    await store.decide_approval(call_id, "approved", "dana", "ok")
    await store.report_result(call_id, "succeeded", {"refund_id": "R1"})
    (call,) = await store.list_calls()
    assert (call.status, call.reviewer, call.result) == ("succeeded", "dana", {"refund_id": "R1"})


# --- feedback: what an admin meant, kept with the decision ---

from veto.feedback import Conditions, FeedbackEntry  # noqa: E402

NO_CONDITIONS = Conditions({}, {}, None)


def _entry(
    call_id: str,
    scope: Any = "this_call",
    *,
    outcome: Any = "approved",
    conditions: Conditions = NO_CONDITIONS,
    tool: str = "issue_refund",
    args: dict[str, Any] | None = None,
) -> FeedbackEntry:
    return FeedbackEntry(
        call_id=call_id,
        run_id="r1",
        agent_id="agent",
        tool=tool,
        args=args if args is not None else {"amount": 250},
        policy_version=VERSION,
        violations=[{"policy_id": "p1", "effect": "block", "message": "nope", "error": False}],
        outcome=outcome,
        reviewer="dana",
        reason="damaged",
        scope=scope,
        conditions=conditions,
    )


@pytest.mark.parametrize(
    ("scope", "conditions", "learnable"),
    [
        ("this_call", NO_CONDITIONS, False),
        ("category", Conditions({"amount": 500.0}, {"reason": "damaged"}, "agent"), True),
        ("suggest", NO_CONDITIONS, True),
    ],
)
async def test_each_scope_round_trips(
    make_store: StoreFactory, scope: str, conditions: Conditions, learnable: bool
) -> None:
    store = await make_store(clock=FakeClock())
    call_id = await _pending(store)
    entry = _entry(call_id, scope, conditions=conditions)
    rec = await store.decide_approval(call_id, "approved", "dana", "damaged", entry)
    assert rec.status == "approved"
    (row,) = await store.list_feedback()
    assert row.entry == entry
    assert row.entry.learnable is learnable
    assert row.created_at == rec.reviewed_at
    assert row.feedback_id


async def test_a_denial_is_feedback_too(make_store: StoreFactory) -> None:
    store = await make_store()
    call_id = await _pending(store)
    await store.decide_approval(
        call_id,
        "denied",
        "dana",
        "no",
        _entry(
            call_id,
            "category",
            outcome="denied",
            conditions=Conditions({"amount": 100.0}, {}, None),
        ),
    )
    (row,) = await store.list_feedback()
    assert row.entry.outcome == "denied" and row.entry.scope == "category"


async def test_a_decision_without_feedback_writes_no_row(make_store: StoreFactory) -> None:
    store = await make_store()
    call_id = await _pending(store)
    await store.decide_approval(call_id, "approved", "dana", "")
    assert await store.list_feedback() == []


async def test_deciding_twice_keeps_one_feedback_row(make_store: StoreFactory) -> None:
    store = await make_store()
    call_id = await _pending(store)
    await store.decide_approval(call_id, "approved", "dana", "", _entry(call_id))
    with pytest.raises(ConflictError):
        await store.decide_approval(call_id, "denied", "eli", "", _entry(call_id, outcome="denied"))
    (row,) = await store.list_feedback()
    assert row.entry.outcome == "approved"


async def test_two_admins_at_once_leave_one_winner_and_one_row(make_store: StoreFactory) -> None:
    store = await make_store()
    call_id = await _pending(store)
    results = await asyncio.gather(
        store.decide_approval(call_id, "approved", "a", "", _entry(call_id)),
        store.decide_approval(call_id, "denied", "b", "", _entry(call_id, outcome="denied")),
        return_exceptions=True,
    )
    assert sum(isinstance(r, ConflictError) for r in results) == 1
    assert len(await store.list_feedback()) == 1


async def test_feedback_for_an_unknown_call_is_not_found(make_store: StoreFactory) -> None:
    store = await make_store()
    with pytest.raises(NotFoundError):
        await store.decide_approval("nope", "approved", "dana", "", _entry("nope"))
    assert await store.list_feedback() == []


async def test_list_feedback_filters_orders_and_limits(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    ids = [await _pending(store, run_id=f"r{i}") for i in range(3)]
    scopes = ["this_call", "suggest", "suggest"]
    for cid, scope in zip(ids, scopes, strict=True):
        await store.decide_approval(cid, "approved", "dana", "", _entry(cid, scope))
    other, _ = await store.check(
        _inp(run_id="r9", tool="send_email"), lambda _s: _decided("require_approval")
    )
    await store.decide_approval(
        other.call_id, "approved", "dana", "", _entry(other.call_id, "suggest", tool="send_email")
    )
    everything = await store.list_feedback()
    assert [r.entry.call_id for r in everything] == [other.call_id, *reversed(ids)]  # newest first
    assert len(await store.list_feedback(scope="suggest")) == 3
    assert [r.entry.call_id for r in await store.list_feedback(tool="send_email")] == [
        other.call_id
    ]
    assert len(await store.list_feedback(limit=2)) == 2


async def test_a_successful_tool_is_never_feedback(make_store: StoreFactory) -> None:
    store = await make_store()
    allowed, _ = await store.check(_inp(), _allow)
    await store.report_result(allowed.call_id, "succeeded", {"ok": True})
    held = await _pending(store)
    await store.decide_approval(held, "approved", "dana", "")
    await store.report_result(held, "succeeded", {"ok": True})
    assert await store.list_feedback() == []


async def test_purge_deletes_only_older_feedback_and_touches_no_call(
    make_store: StoreFactory,
) -> None:
    clock = FakeClock()
    store = await make_store(clock=clock)
    old = await _pending(store, run_id="old")
    await store.decide_approval(old, "approved", "dana", "", _entry(old))
    cutoff = clock.now  # the next decision happens at or after this moment
    new = await _pending(store, run_id="new")
    await store.decide_approval(new, "approved", "dana", "", _entry(new))
    calls_before = await store.list_calls()
    assert await store.purge_feedback(cutoff) == 1
    assert [r.entry.call_id for r in await store.list_feedback()] == [new]
    assert await store.list_calls() == calls_before
    assert await store.purge_feedback(cutoff) == 0


# --- policy versions: immutable rule sets, and which one is active ---

from veto.state import PolicyVersion  # noqa: E402


def _pv(name: str, content: str | None = None, author: str = "dana") -> PolicyVersion:
    return PolicyVersion(
        version=f"sha256:{name:0<12}",
        content=content if content is not None else f"version: 1\n# {name} é\n",
        author=author,
        parent="ignored",
        created_at=T0,
    )


async def test_the_first_publish_needs_nothing_active_and_becomes_active(
    make_store: StoreFactory,
) -> None:
    store = await make_store(clock=FakeClock())
    assert await store.get_active_policy() is None
    first = await store.publish_policy(_pv("a"), None)
    assert (first.parent, first.author) == (None, "dana")
    assert await store.get_active_policy() == first
    with pytest.raises(ConflictError):
        await store.publish_policy(_pv("b"), None)
    assert await store.get_active_policy() == first


async def test_publishing_over_the_active_parent_switches_and_records_who_and_when(
    make_store: StoreFactory,
) -> None:
    store = await make_store(clock=FakeClock())
    one = await store.publish_policy(_pv("a"), None)
    two = await store.publish_policy(_pv("b", author="eli"), one.version)
    assert (two.parent, two.author) == (one.version, "eli")
    assert two.created_at > one.created_at
    assert await store.get_active_policy() == two
    assert await store.get_policy_version(one.version) == one  # nothing edited in place
    assert [v.version for v in await store.list_policy_versions()] == [two.version, one.version]
    acts = await store.list_activations()
    assert [(a.version, a.previous, a.actor) for a in acts] == [
        (two.version, one.version, "eli"),
        (one.version, None, "dana"),
    ]


async def test_a_stale_parent_changes_nothing(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    one = await store.publish_policy(_pv("a"), None)
    two = await store.publish_policy(_pv("b"), one.version)
    with pytest.raises(ConflictError, match="active"):
        await store.publish_policy(_pv("c"), one.version)
    assert await store.get_active_policy() == two
    assert len(await store.list_policy_versions()) == 2
    assert len(await store.list_activations()) == 2
    with pytest.raises(NotFoundError):
        await store.get_policy_version(_pv("c").version)


async def test_republishing_the_active_version_writes_nothing(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    one = await store.publish_policy(_pv("a"), None)
    again = await store.publish_policy(_pv("a", author="other"), "stale-or-not")
    assert again == one
    assert len(await store.list_activations()) == 1


async def test_publishing_an_older_id_again_reactivates_it_without_changing_it(
    make_store: StoreFactory,
) -> None:
    store = await make_store(clock=FakeClock())
    one = await store.publish_policy(_pv("a"), None)
    two = await store.publish_policy(_pv("b"), one.version)
    back = await store.publish_policy(_pv("a", content="different", author="eve"), two.version)
    assert back == one  # same stored row: content, author, time
    assert await store.get_active_policy() == one
    assert len(await store.list_policy_versions()) == 2
    assert len(await store.list_activations()) == 3


async def test_activate_rolls_back_and_checks_what_it_is_told(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    one = await store.publish_policy(_pv("a"), None)
    two = await store.publish_policy(_pv("b"), one.version)
    with pytest.raises(NotFoundError):
        await store.activate_policy("sha256:nope", None, "dana")
    with pytest.raises(ConflictError):
        await store.activate_policy(one.version, one.version, "dana")  # active is two
    assert await store.get_active_policy() == two
    back = await store.activate_policy(one.version, two.version, "eli")
    assert back == one and await store.get_active_policy() == one
    assert (await store.list_activations())[0].actor == "eli"
    count = len(await store.list_activations())
    assert await store.activate_policy(one.version, None, "eli") == one  # already active
    assert len(await store.list_activations()) == count
    assert await store.activate_policy(two.version, None, "eli") == two  # None: not checked


async def test_stored_content_is_kept_byte_for_byte(make_store: StoreFactory) -> None:
    store = await make_store()
    text = "version: 1\npolicies:\n  - id: x # café ✓\n\n"
    pv = await store.publish_policy(_pv("a", content=text), None)
    assert (await store.get_policy_version(pv.version)).content == text


async def test_two_publishes_on_one_parent_leave_one_winner(make_store: StoreFactory) -> None:
    store = await make_store()
    base = await store.publish_policy(_pv("a"), None)
    results = await asyncio.gather(
        store.publish_policy(_pv("b"), base.version),
        store.publish_policy(_pv("c"), base.version),
        return_exceptions=True,
    )
    assert sum(isinstance(r, ConflictError) for r in results) == 1
    assert len(await store.list_policy_versions()) == 2
    assert len(await store.list_activations()) == 2


async def test_versions_touch_no_calls_or_feedback(make_store: StoreFactory) -> None:
    store = await make_store()
    await store.check(_inp(), _allow)
    calls = await store.list_calls()
    await store.publish_policy(_pv("a"), None)
    assert await store.list_calls() == calls and await store.list_feedback() == []


# --- trusted context (D-041, D-042) ---

CLAIM = {"claim": {"verified": True}}


def _with_context(
    context: dict[str, Any], run_id: str = "r1", key: str | None = None
) -> CheckInput:
    return CheckInput(run_id, "agent", "lookup", {}, key, context)


async def test_context_is_stored_with_the_call(make_store: StoreFactory) -> None:
    store = await make_store()
    rec, _ = await store.check(_with_context(CLAIM), _allow)
    assert rec.context == CLAIM
    assert (await store.get_call(rec.call_id)).context == CLAIM
    view = await store.get_run("r1")
    assert view.calls[0].context == CLAIM


async def test_a_call_without_context_has_empty_context(make_store: StoreFactory) -> None:
    store = await make_store()
    rec, _ = await store.check(_inp(), _allow)
    assert rec.context == {}
    assert (await store.get_call(rec.call_id)).context == {}


async def test_an_idempotent_retry_with_different_context_returns_the_stored_call(
    make_store: StoreFactory,
) -> None:
    store = await make_store()
    first, _ = await store.check(_with_context(CLAIM, key="k"), _allow)
    again, replayed = await store.check(
        _with_context({"claim": {"verified": False}}, key="k"), _allow
    )
    assert replayed is True
    assert again.call_id == first.call_id and again.context == CLAIM


async def test_feedback_keeps_the_context(make_store: StoreFactory) -> None:
    store = await make_store()
    held, _ = await store.check(_with_context(CLAIM), lambda _s: _decided("require_approval"))
    entry = replace(_entry(held.call_id), context=CLAIM)
    await store.decide_approval(held.call_id, "approved", "dana", "ok", entry)
    (row,) = await store.list_feedback()
    assert row.entry.context == CLAIM


# --- shadow candidate: one stored version evaluated next to the active one (D-043) ---


async def test_no_candidate_until_one_is_set(make_store: StoreFactory) -> None:
    store = await make_store()
    assert await store.get_shadow_candidate() is None


async def test_set_then_clear_the_candidate(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    one = await store.publish_policy(_pv("a"), None)
    two = await store.publish_policy(_pv("b"), one.version)
    got = await store.set_shadow_candidate(one.version, "dana")
    assert (got.version, got.actor) == (one.version, "dana")
    assert await store.get_shadow_candidate() == got
    cleared = await store.set_shadow_candidate(None, "eli")
    assert cleared.version is None and cleared.actor == "eli"
    assert (await store.get_shadow_candidate()) == cleared
    again = await store.set_shadow_candidate(two.version, "dana")
    assert (await store.get_shadow_candidate()) == again


async def test_a_candidate_must_be_a_stored_version(make_store: StoreFactory) -> None:
    store = await make_store()
    await store.publish_policy(_pv("a"), None)
    with pytest.raises(NotFoundError):
        await store.set_shadow_candidate(_pv("zzz").version, "dana")
    assert await store.get_shadow_candidate() is None


# --- shadow results: what the candidate decided for a call (D-044) ---

from veto.state.base import ShadowResult  # noqa: E402

_SHADOW = ShadowResult(
    "sha256:cand00000000",
    "allow",
    [Violation("p1", "warn", "careful", False)],
)


async def test_a_shadow_result_is_stored_on_the_call(make_store: StoreFactory) -> None:
    store = await make_store()
    rec, _ = await store.check(_inp(), _allow)
    assert rec.shadow is None
    await store.record_shadow(rec.call_id, _SHADOW)
    assert (await store.get_call(rec.call_id)).shadow == _SHADOW
    assert (await store.get_run("r1")).calls[0].shadow == _SHADOW


async def test_recording_a_shadow_twice_keeps_the_first(make_store: StoreFactory) -> None:
    store = await make_store()
    rec, _ = await store.check(_inp(), _allow)
    await store.record_shadow(rec.call_id, _SHADOW)
    await store.record_shadow(rec.call_id, ShadowResult("sha256:other0000000", "block", []))
    assert (await store.get_call(rec.call_id)).shadow == _SHADOW


async def test_recording_a_shadow_for_an_unknown_call_is_not_found(
    make_store: StoreFactory,
) -> None:
    store = await make_store()
    with pytest.raises(NotFoundError):
        await store.record_shadow("call_nope", _SHADOW)


async def test_a_shadow_result_does_not_change_the_stored_decision(
    make_store: StoreFactory,
) -> None:
    store = await make_store()
    held, _ = await store.check(_inp(), lambda _s: _decided("require_approval"))
    await store.record_shadow(held.call_id, _SHADOW)
    after = await store.get_call(held.call_id)
    assert (after.decision, after.status, after.violations) == (
        held.decision,
        held.status,
        held.violations,
    )


# --- the shadow report (D-045) ---


def _shadowed(version: str, decision: str, rules: tuple[str, ...] = ()) -> ShadowResult:
    return ShadowResult(version, decision, [Violation(r, "block", "m", False) for r in rules])


async def _seed_shadows(store: Any) -> tuple[str, str]:
    """Four calls shadowed by cand A (two disagree), one by cand B, one not shadowed."""
    a, b = "sha256:aaaaaaaaaaaa", "sha256:bbbbbbbbbbbb"
    plan = [
        ("c1", "allow", _shadowed(a, "allow")),
        ("c2", "allow", _shadowed(a, "block", ("hard",))),
        ("c3", "require_approval", _shadowed(a, "allow")),
        ("c4", "allow", _shadowed(a, "allow")),
        ("c5", "allow", _shadowed(b, "block", ("hard",))),
        ("c6", "allow", None),
    ]
    for run, decision, shadow in plan:
        rec, _ = await store.check(_inp(run_id=run), lambda _s, d=decision: _decided(d))
        if shadow is not None:
            await store.record_shadow(rec.call_id, shadow)
    return a, b


async def test_the_report_counts_one_candidate_and_ignores_the_rest(
    make_store: StoreFactory,
) -> None:
    store = await make_store(clock=FakeClock())
    a, b = await _seed_shadows(store)
    rep = await store.shadow_report(a)
    assert (rep.checks, rep.disagreements) == (4, 2)
    assert rep.by_change == {"allow -> block": 1, "require_approval -> allow": 1}
    assert rep.by_rule == {"hard": 1, "p1": 1}
    assert [s.run_id for s in rep.samples] == ["c3", "c2"]
    assert rep.first_at is not None and rep.last_at is not None and rep.first_at < rep.last_at
    other = await store.shadow_report(b)
    assert (other.checks, other.disagreements) == (1, 1)
    assert (await store.shadow_report("sha256:cccccccccccc")).checks == 0


async def test_the_report_marks_a_cut_off_scan(
    make_store: StoreFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = await make_store(clock=FakeClock())
    a, _ = await _seed_shadows(store)
    monkeypatch.setattr("veto.state.shadow_report.SCAN_CAP", 1)
    rep = await store.shadow_report(a)
    assert rep.disagreements == 2 and rep.truncated is True
    assert [s.run_id for s in rep.samples] == ["c3"]


def _sug(name: str, **kw: Any) -> Suggestion:
    base: dict[str, Any] = {
        "id": "ignored",
        "status": "proposed",
        "template": "narrow",
        "tool": "issue_refund",
        "rule_id": "refund-held",
        "base_version": "sha256:aaaaaaaaaaaa",
        "candidate_version": f"sha256:{name:0<12}",
        "content": f"version: 1\n# {name} é\n",
        "scope": {
            "tool": "issue_refund",
            "equals": {"category": "damaged"},
            "max": {"amount": 300},
        },
        "reason": "3 agreeing decisions by dana: damaged parcel",
        "feedback_ids": ["f1", "f2", "f3"],
        "gates": {"passed": True, "checks": [{"name": "compiles", "passed": True, "detail": "ok"}]},
        "author": "veto-cli",
        "created_at": datetime(2000, 1, 1, tzinfo=UTC),
    }
    base.update(kw)
    return Suggestion(**base)


async def test_a_suggestion_round_trips_every_field(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    added = await store.add_suggestion(_sug("a"))
    assert added.id != "ignored" and added.status == "proposed"
    assert added.created_at.year == 2026  # the store's clock, not the one on the object
    assert await store.get_suggestion(added.id) == added
    want = _sug("a")
    for f in ("template", "tool", "rule_id", "base_version", "candidate_version", "content"):
        assert getattr(added, f) == getattr(want, f)
    assert added.scope == want.scope and added.gates == want.gates
    assert added.feedback_ids == ["f1", "f2", "f3"] and added.decided_by is None


async def test_suggestions_list_newest_first_and_by_status(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    one = await store.add_suggestion(_sug("a"))
    two = await store.add_suggestion(_sug("b"))
    await store.decide_suggestion(one.id, "rejected", "dana", "too wide")
    assert [s.id for s in await store.list_suggestions()] == [two.id, one.id]
    assert [s.id for s in await store.list_suggestions("proposed")] == [two.id]
    assert [s.id for s in await store.list_suggestions("rejected")] == [one.id]
    assert len(await store.list_suggestions(limit=1)) == 1


async def test_the_same_candidate_is_suggested_once_in_any_status(
    make_store: StoreFactory,
) -> None:
    store = await make_store()
    first = await store.add_suggestion(_sug("a"))
    with pytest.raises(ConflictError):
        await store.add_suggestion(_sug("a"))
    await store.decide_suggestion(first.id, "rejected", "dana", "no")
    with pytest.raises(ConflictError):
        await store.add_suggestion(_sug("a"))


async def test_a_suggestion_is_decided_once(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    s = await store.add_suggestion(_sug("a"))
    done = await store.decide_suggestion(s.id, "accepted", "dana", "ok", "sha256:bbbbbbbbbbbb")
    assert (done.status, done.decided_by, done.decision_reason) == ("accepted", "dana", "ok")
    assert done.accepted_version == "sha256:bbbbbbbbbbbb" and done.decided_at is not None
    assert await store.get_suggestion(s.id) == done
    with pytest.raises(ConflictError):
        await store.decide_suggestion(s.id, "rejected", "dana", "changed my mind")
    with pytest.raises(NotFoundError):
        await store.get_suggestion("nope")
    with pytest.raises(NotFoundError):
        await store.decide_suggestion("nope", "rejected", "dana", "")


async def test_two_admins_deciding_a_suggestion_at_once_one_wins(
    make_store: StoreFactory,
) -> None:
    store = await make_store()
    s = await store.add_suggestion(_sug("a"))
    results = await asyncio.gather(
        store.decide_suggestion(s.id, "accepted", "a", ""),
        store.decide_suggestion(s.id, "rejected", "b", ""),
        return_exceptions=True,
    )
    assert sorted(type(r).__name__ for r in results) == ["ConflictError", "Suggestion"]


async def test_a_stored_version_is_readable_but_not_active(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    active = _pv("a")
    await store.publish_policy(active, None)
    before = await store.list_activations()
    put = await store.put_policy_version(_pv("b", author="veto-cli"))
    assert (await store.get_policy_version(put.version)).content == put.content
    assert (await store.get_active_policy()) is not None
    assert (await store.get_active_policy()).version == active.version  # type: ignore[union-attr]
    assert await store.list_activations() == before


async def test_putting_an_existing_version_keeps_its_row(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    first = await store.put_policy_version(_pv("b", "original", author="dana"))
    again = await store.put_policy_version(_pv("b", "other", author="eve"))
    assert again == first and again.content == "original"


async def test_the_report_counts_unexpected_disagreements_the_same_in_both_stores(
    make_store: StoreFactory,
) -> None:
    store = await make_store(clock=FakeClock())
    a, _ = await _seed_shadows(store)
    plain = await store.shadow_report(a)
    assert plain.unexpected is None
    rep = await store.shadow_report(a, expected=lambda r: r.tool == "x" or r.decision == "allow")
    assert (rep.disagreements, rep.unexpected) == (2, 1)  # c3 differs from allow
    none = await store.shadow_report(a, expected=lambda _r: True)
    assert none.unexpected == 0


def _setting(tool: str, mode: str = "suggest", **limits: Any) -> AutoSetting:
    return AutoSetting(tool, mode, limits, "dana", datetime(2000, 1, 1, tzinfo=UTC))  # type: ignore[arg-type]


async def test_auto_setting_upsert_and_list(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    assert await store.get_auto_setting("refund") is None
    await store.set_auto_setting(_setting("zeta"))
    first = await store.set_auto_setting(_setting("refund", "bounded", ceilings={"amount": 300}))
    assert first.updated_at.year == 2026  # the store's clock
    again = await store.set_auto_setting(_setting("refund", "suggest"))
    assert again.mode == "suggest" and again.limits == {} and again.updated_at > first.updated_at
    assert await store.get_auto_setting("refund") == again
    assert [s.tool for s in await store.list_auto_settings()] == ["refund", "zeta"]


def _act(version: str, **kw: Any) -> AutoActivation:
    base: dict[str, Any] = {
        "id": "ignored",
        "tool": "refund",
        "suggestion_id": "s1",
        "version": version,
        "previous": "sha256:aaaaaaaaaaaa",
        "diff": [{"rule_id": "r", "kind": "changed"}],
        "evidence": {"feedback": 5, "checks": 60},
        "gates": {"passed": True},
        "authority": {"kind": "auto", "limits": {"min_checks": 50}},
        "activated_at": T0,
        "watch_until": T0 + timedelta(hours=2),
        "status": "watching",
    }
    base.update(kw)
    return AutoActivation(**base)


async def test_auto_activation_roundtrip_and_unique_version(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    added = await store.add_auto_activation(_act("sha256:bbbbbbbbbbbb"))
    assert added.id != "ignored" and added.status == "watching" and added.closed_at is None
    assert await store.get_auto_activation(added.id) == added
    want = _act("sha256:bbbbbbbbbbbb")
    for f in ("tool", "suggestion_id", "version", "previous", "diff", "evidence", "gates"):
        assert getattr(added, f) == getattr(want, f)
    assert added.authority == want.authority and added.activated_at == T0
    assert added.watch_until == T0 + timedelta(hours=2) and added.outcome == {}
    with pytest.raises(ConflictError):
        await store.add_auto_activation(_act("sha256:bbbbbbbbbbbb"))
    with pytest.raises(NotFoundError):
        await store.get_auto_activation("nope")


async def test_close_auto_activation_once(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    a = await store.add_auto_activation(_act("sha256:bbbbbbbbbbbb"))
    at = T0 + timedelta(hours=1)
    done = await store.close_auto_activation(a.id, "rolled_back", "errors", {"rate": 0.4}, at)
    assert (done.status, done.close_reason, done.outcome) == (
        "rolled_back",
        "errors",
        {"rate": 0.4},
    )
    assert done.closed_at == at and await store.get_auto_activation(a.id) == done
    with pytest.raises(ConflictError):
        await store.close_auto_activation(a.id, "confirmed", "late", {}, at)
    with pytest.raises(NotFoundError):
        await store.close_auto_activation("nope", "confirmed", "", {}, at)


async def test_list_auto_activations_filters(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    one = await store.add_auto_activation(_act("sha256:bbbbbbbbbbbb"))
    two = await store.add_auto_activation(
        _act("sha256:cccccccccccc", tool="ship", activated_at=T0 + timedelta(minutes=5))
    )
    await store.close_auto_activation(one.id, "confirmed", "calm", {}, T0)
    assert [a.id for a in await store.list_auto_activations()] == [two.id, one.id]
    assert [a.id for a in await store.list_auto_activations(tool="refund")] == [one.id]
    assert [a.id for a in await store.list_auto_activations(status="watching")] == [two.id]
    assert len(await store.list_auto_activations(limit=1)) == 1


async def test_call_stats_counts_window_and_version(make_store: StoreFactory) -> None:
    store = await make_store(clock=FakeClock())
    v2 = "sha256:222222222222"

    def decide_as(decision: str, version: str) -> Decide:
        def decide(_: RunState) -> Decided:
            d = _decided(decision)
            return Decided(replace(d.decision, policy_version=version), 7)

        return decide

    plan = [
        ("refund", "allow", VERSION, "succeeded"),
        ("refund", "allow", VERSION, "failed"),
        ("refund", "allow", v2, "failed"),
        ("refund", "block", v2, None),
        ("refund", "require_approval", v2, None),
        ("ship", "allow", v2, "succeeded"),
    ]
    stamps = []
    for i, (tool, decision, version, final) in enumerate(plan):
        rec, _ = await store.check(_inp(run_id=f"r{i}", tool=tool), decide_as(decision, version))
        stamps.append(rec.created_at)
        if final is not None:
            await store.report_result(rec.call_id, final, {})
    far = T0 + timedelta(days=1)
    every = await store.call_stats("refund", T0 - timedelta(days=1), far)
    assert every.total == 5 and every.reported == 3 and every.failed == 2
    assert every.by_decision == {"allow": 3, "block": 1, "require_approval": 1}
    only_v2 = await store.call_stats("refund", T0 - timedelta(days=1), far, v2)
    assert (only_v2.total, only_v2.reported, only_v2.failed) == (3, 1, 1)
    # the window is [start, end): start inclusive, end exclusive
    win = await store.call_stats("refund", stamps[1], stamps[3])
    assert win.total == 2 and win.reported == 2
    assert (await store.call_stats("nothing", T0, far)) == (await store.call_stats("x", far, far))
