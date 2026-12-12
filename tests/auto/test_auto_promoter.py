"""The promoter: activates inside limits, waits outside them, watches and rolls back (D-051..54)."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from veto.api.runtime import PolicyRuntime
from veto.auto.limits import AutoLimits
from veto.auto.promoter import AutoPromoter, Outcome
from veto.engine import Decision, Engine, RunState
from veto.learn.scope import Scope
from veto.policy import parse_policies
from veto.state import AutoSetting, CheckInput, Decided, PolicyVersion, Store, Suggestion
from veto.state.base import ShadowResult

StoreFactory = Callable[..., Awaitable[Store]]
T0 = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)

ACTIVE = """\
version: 1
policies:
  - id: refund-held
    description: large refunds are held
    tools: [refund]
    effect: require_approval
    violation: "call.args.amount > 100"
    message: held
  - id: no-wipe
    description: never wipe
    tools: [wipe]
    effect: block
    violation: "true"
    message: "never"
    locked: true
"""
NARROW = ACTIVE.replace(
    '"call.args.amount > 100"',
    "'(call.args.amount > 100) && !(has(call.args.category) && call.args.category == \"damaged\")'",
)
LIMITS = {
    "equals": {"category": ["damaged"]},
    "ceilings": {"amount": 300},
    "min_checks": 10,
    "min_shadow_minutes": 60,
}
SCOPE = Scope("refund", {"category": "damaged"}, {"amount": 250.0}).to_json()
PASSED = {"passed": True, "checks": [{"name": "compiles", "passed": True, "detail": "ok"}]}


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += timedelta(**kw)


@dataclass
class Rig:
    store: Store
    clock: Clock
    runtime: PolicyRuntime
    promoter: AutoPromoter
    start: str
    events: list[dict[str, Any]] = field(default_factory=list)

    async def active(self) -> str:
        live = await self.store.get_active_policy()
        assert live is not None
        return live.version


async def build(make_store: StoreFactory, notify: Any = None) -> Rig:
    clock = Clock()
    store = await make_store(clock=clock)
    engine = Engine.from_policy_set(parse_policies(ACTIVE, "a.yaml"))
    runtime = PolicyRuntime(engine, store)
    await runtime.sync()
    rig = Rig(store, clock, runtime, None, engine.policy_version)  # type: ignore[arg-type]

    async def collect(event: dict[str, Any]) -> None:
        rig.events.append(event)

    rig.promoter = AutoPromoter(runtime, store, clock=clock, notify=notify or collect)
    return rig


async def set_mode(rig: Rig, mode: str = "bounded", limits: dict[str, Any] | None = None) -> None:
    await rig.store.set_auto_setting(
        AutoSetting("refund", mode, LIMITS if limits is None else limits, "dana", T0)  # type: ignore[arg-type]
    )


async def suggest(
    rig: Rig, content: str = NARROW, scope: dict[str, Any] = SCOPE, feedback: int = 5, **kw: Any
) -> Suggestion:
    base = await rig.active()
    pv = parse_policies(content)
    await rig.store.put_policy_version(PolicyVersion(pv.version, content, "t", base, T0))
    fields: dict[str, Any] = {
        "id": "", "status": "proposed", "template": "narrow", "tool": "refund",
        "rule_id": "refund-held", "base_version": base, "candidate_version": pv.version,
        "content": content, "scope": scope, "reason": "r",
        "feedback_ids": [f"f{i}" for i in range(feedback)], "gates": PASSED, "author": "cli",
        "created_at": T0,
    }  # fmt: skip
    fields.update(kw)
    return await rig.store.add_suggestion(Suggestion(**fields))


def _decided(decision: str, version: str) -> Callable[[RunState], Decided]:
    return lambda _s: Decided(Decision(decision, [], version), 5)


async def calls(
    rig: Rig,
    n: int,
    decision: str,
    version: str,
    *,
    failed: int = 0,
    succeeded: int = 0,
    amount: float = 200,
    category: str = "damaged",
    shadow: str | None = None,
    tool: str = "refund",
) -> None:
    for i in range(n):
        run = f"{tool}-{decision}-{version[-4:]}-{rig.clock.now.timestamp()}-{i}"
        inp = CheckInput(run, "a", tool, {"amount": amount, "category": category}, None)
        rec, _ = await rig.store.check(inp, _decided(decision, version))
        if i < failed:
            await rig.store.report_result(rec.call_id, "failed", {})
        elif i < failed + succeeded:
            await rig.store.report_result(rec.call_id, "succeeded", {})
        if shadow is not None:
            await rig.store.record_shadow(rec.call_id, ShadowResult(shadow, "allow", []))


async def ready(
    rig: Rig,
    *,
    checks: int = 25,
    feedback: int = 5,
    advance: bool = True,
    mode: str | None = "bounded",
    limits: dict[str, Any] | None = None,
    **kw: Any,
) -> Suggestion:
    """A bounded tool, a suggestion in scope, its candidate loaded and shadowed for a while."""
    if mode is not None:
        await set_mode(rig, mode, limits)
    s = await suggest(rig, feedback=feedback, **kw)
    await rig.runtime.set_candidate(s.candidate_version, "dana")
    await calls(rig, checks, "require_approval", rig.start, shadow=s.candidate_version)
    if advance:
        rig.clock.advance(hours=2)
    return s


def kinds(outcomes: list[Outcome]) -> list[str]:
    return [o.kind for o in outcomes]


async def test_inside_limits_activates_and_records(make_store: StoreFactory) -> None:
    rig = await build(make_store)
    s = await ready(rig)
    out = await rig.promoter.run()
    assert kinds(out) == ["activated"] and out[0].tool == "refund"
    assert await rig.active() == s.candidate_version
    done = await rig.store.get_suggestion(s.id)
    assert (done.status, done.decided_by, done.accepted_version) == (
        "accepted", "auto", s.candidate_version,
    )  # fmt: skip
    (act,) = await rig.store.list_auto_activations()
    assert (act.status, act.tool, act.version, act.previous) == (
        "watching", "refund", s.candidate_version, rig.start,
    )  # fmt: skip
    assert act.suggestion_id == s.id and act.gates == PASSED
    assert act.authority == {"kind": "auto", "limits": AutoLimits.parse(LIMITS).to_json()}
    assert act.evidence["feedback"] == 5 and act.evidence["shadow"]["checks"] == 25
    assert act.evidence["shadow"]["unexpected"] == 0
    assert act.diff == [{"rule_id": "refund-held", "kind": "changed", "fields": ["violation"]}]
    assert act.activated_at == rig.clock.now and act.watch_until == rig.clock.now + timedelta(
        minutes=120
    )
    (event,) = rig.events
    assert event["event"] == "auto_activated"
    assert (event["tool"], event["version"], event["previous"]) == (
        "refund", s.candidate_version, rig.start,
    )  # fmt: skip
    assert event["rule_id"] == "refund-held" and event["suggestion"] == s.id
    assert "args" not in event


@pytest.mark.parametrize(
    ("scope", "word"),
    [
        (Scope("refund", {"category": "late"}, {"amount": 250.0}).to_json(), "category"),
        (Scope("refund", {"category": "damaged"}, {"amount": 400.0}).to_json(), "amount"),
        (Scope("refund", {}, {"amount": 250.0}).to_json(), "pin"),
    ],
)
async def test_outside_limits_waits_and_changes_nothing(
    make_store: StoreFactory, scope: dict[str, Any], word: str
) -> None:
    rig = await build(make_store)
    await ready(rig, scope=scope)
    out = await rig.promoter.run()
    assert kinds(out) == ["outside_limits"] and word in out[0].detail
    assert await rig.active() == rig.start
    assert await rig.store.list_auto_activations() == [] and rig.events == []


@pytest.mark.parametrize(
    ("what", "word"),
    [("feedback", "decisions"), ("checks", "shadow checks"), ("minutes", "minutes"),
     ("unexpected", "unexpected")],
)  # fmt: skip
async def test_not_enough_evidence_waits(make_store: StoreFactory, what: str, word: str) -> None:
    rig = await build(make_store)
    s = await ready(
        rig,
        feedback=3 if what == "feedback" else 5,
        checks=5 if what == "checks" else 25,
        advance=what != "minutes",
    )
    if what == "unexpected":  # the candidate would allow a call outside the scope
        await calls(rig, 1, "require_approval", rig.start, amount=280, shadow=s.candidate_version)
    out = await rig.promoter.run()
    assert kinds(out) == ["waiting"] and word in out[0].detail
    assert await rig.active() == rig.start and await rig.store.list_auto_activations() == []


async def test_dry_run_writes_nothing(make_store: StoreFactory) -> None:
    rig = await build(make_store)
    s = await ready(rig)
    out = await rig.promoter.run(act=False)
    assert kinds(out) == ["waiting"] and out[0].detail.startswith("would activate")
    assert await rig.active() == rig.start
    assert (await rig.store.get_suggestion(s.id)).status == "proposed"
    assert await rig.store.list_auto_activations() == [] and rig.events == []
    # and with the slot empty, a dry run does not load the candidate
    await rig.runtime.set_candidate(None, "dana")
    out = await rig.promoter.run(act=False)
    assert out[0].detail.startswith("would start")
    row = await rig.store.get_shadow_candidate()
    assert row is None or row.version is None


async def test_loads_the_candidate_only_into_an_empty_slot(make_store: StoreFactory) -> None:
    rig = await build(make_store)
    await set_mode(rig)
    s = await suggest(rig)
    other = await suggest(rig, ACTIVE.replace("large refunds", "big refunds"), tool="ship")
    await rig.runtime.set_candidate(other.candidate_version, "dana")
    out = await rig.promoter.run()
    assert kinds(out) == ["waiting"] and "in use" in out[0].detail
    row = await rig.store.get_shadow_candidate()
    assert row is not None and row.version == other.candidate_version
    await rig.runtime.set_candidate(None, "dana")
    out = await rig.promoter.run()
    assert kinds(out) == ["waiting"] and "started" in out[0].detail
    row = await rig.store.get_shadow_candidate()
    assert row is not None and row.version == s.candidate_version


async def test_two_promoters_one_activation(make_store: StoreFactory) -> None:
    one = await build(make_store)
    s = await ready(one)
    engine = Engine.from_policy_set(parse_policies(ACTIVE, "a.yaml"))
    second_runtime = PolicyRuntime(engine, one.store)  # another server on the same store
    await second_runtime.sync()
    two = AutoPromoter(second_runtime, one.store, clock=one.clock, notify=None)
    await asyncio.gather(one.promoter.run(), two.run())
    assert len(await one.store.list_auto_activations()) == 1
    assert await one.active() == s.candidate_version
    published = [a.version for a in await one.store.list_activations()]
    assert published.count(s.candidate_version) == 1
    assert (await one.store.get_suggestion(s.id)).decided_by == "auto"


@pytest.mark.parametrize("mode", ["suggest", "manual", None])
async def test_other_modes_are_left_alone(make_store: StoreFactory, mode: str | None) -> None:
    rig = await build(make_store)
    s = await ready(rig, mode=mode)
    assert await rig.promoter.run() == []
    assert (await rig.store.get_suggestion(s.id)).status == "proposed"
    assert await rig.active() == rig.start


async def test_a_hold_suggestion_is_never_automatic(make_store: StoreFactory) -> None:
    rig = await build(make_store)
    await ready(rig, template="hold")
    out = await rig.promoter.run()
    assert kinds(out) == ["outside_limits"] and "narrow" in out[0].detail


async def test_a_stale_suggestion_is_skipped(make_store: StoreFactory) -> None:
    rig = await build(make_store)
    s = await ready(rig)
    await rig.runtime.publish(ACTIVE.replace("large refunds", "big refunds"), "dana", rig.start)
    out = await rig.promoter.run()
    assert kinds(out) == ["waiting"] and "stale" in out[0].detail
    assert (await rig.store.get_suggestion(s.id)).status == "proposed"


async def activated(rig: Rig, **kw: Any) -> tuple[Suggestion, Any]:
    s = await ready(rig, **kw)
    assert kinds(await rig.promoter.run()) == ["activated"]
    (act,) = await rig.store.list_auto_activations()
    return s, act


async def test_one_watching_blocks_the_next_for_that_tool(make_store: StoreFactory) -> None:
    rig = await build(make_store)
    await activated(rig)
    second = await suggest(rig, NARROW.replace("large refunds", "big refunds"))
    out = await rig.promoter.run()
    assert kinds(out) == ["watching", "waiting"] and "watched" in out[1].detail
    assert (await rig.store.get_suggestion(second.id)).status == "proposed"


async def test_a_spike_in_errors_rolls_back(make_store: StoreFactory) -> None:
    rig = await build(make_store)
    s, act = await activated(rig, limits={**LIMITS, "max_mix_shift": 1.0})  # errors alone
    rig.clock.advance(minutes=10)
    await calls(rig, 25, "allow", s.candidate_version, failed=10, succeeded=15)
    out = await rig.promoter.run()
    assert kinds(out) == ["rolled_back"] and "error rate" in out[0].detail
    assert await rig.active() == rig.start
    closed = await rig.store.get_auto_activation(act.id)
    assert closed.status == "rolled_back" and closed.closed_at == rig.clock.now
    assert closed.outcome["error_rate"] == 0.4 and "error rate" in str(closed.close_reason)
    setting = await rig.store.get_auto_setting("refund")
    assert setting is not None and setting.mode == "suggest" and setting.updated_by == "auto"
    event = rig.events[-1]
    assert event["event"] == "auto_rolled_back" and event["version"] == s.candidate_version
    assert event["previous"] == rig.start and "error rate" in event["reason"]
    assert "args" not in event
    assert await rig.promoter.run() == []  # closed: nothing left to do


async def test_a_mix_shift_rolls_back(make_store: StoreFactory) -> None:
    rig = await build(make_store)
    s, _ = await activated(rig)
    rig.clock.advance(minutes=10)
    await calls(rig, 25, "allow", s.candidate_version, succeeded=25)  # before: all held
    out = await rig.promoter.run()
    assert kinds(out) == ["rolled_back"] and "mix" in out[0].detail
    assert await rig.active() == rig.start


async def test_a_person_publishing_during_the_watch_is_superseded(
    make_store: StoreFactory,
) -> None:
    rig = await build(make_store)
    s, act = await activated(rig)
    theirs, _ = await rig.runtime.publish(
        NARROW.replace("large refunds", "big refunds"), "dana", s.candidate_version
    )
    await calls(rig, 25, "allow", theirs.version, failed=25)  # terrible, but not ours any more
    out = await rig.promoter.run()
    assert kinds(out) == ["superseded"]
    assert await rig.active() == theirs.version
    assert (await rig.store.get_auto_activation(act.id)).status == "superseded"
    setting = await rig.store.get_auto_setting("refund")
    assert setting is not None and setting.mode == "bounded"


async def test_a_calm_watch_is_confirmed_at_the_deadline(make_store: StoreFactory) -> None:
    rig = await build(make_store)
    s, act = await activated(rig)
    rig.clock.advance(minutes=30)
    await calls(rig, 25, "require_approval", s.candidate_version)
    assert kinds(await rig.promoter.run()) == ["watching"]
    rig.clock.advance(minutes=100)
    assert kinds(await rig.promoter.run()) == ["confirmed"]
    done = await rig.store.get_auto_activation(act.id)
    assert done.status == "confirmed" and done.outcome["judged"] is True
    assert await rig.active() == s.candidate_version


async def test_a_quiet_tool_is_confirmed_unjudged(make_store: StoreFactory) -> None:
    rig = await build(make_store)
    _, act = await activated(rig)
    rig.clock.advance(minutes=121)
    assert kinds(await rig.promoter.run()) == ["confirmed"]
    done = await rig.store.get_auto_activation(act.id)
    assert done.outcome["judged"] is False and done.status == "confirmed"


async def test_a_notify_failure_does_not_stop_the_activation(make_store: StoreFactory) -> None:
    async def broken(_: dict[str, Any]) -> None:
        raise RuntimeError("webhook down")

    rig = await build(make_store, notify=broken)
    s = await ready(rig)
    assert kinds(await rig.promoter.run()) == ["activated"]
    assert await rig.active() == s.candidate_version


async def test_a_store_failure_in_the_watch_is_an_error_and_is_retried(
    make_store: StoreFactory, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    rig = await build(make_store)
    s, act = await activated(rig)
    real = rig.store.call_stats

    async def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("db gone password=hunter2")

    monkeypatch.setattr(rig.store, "call_stats", boom)
    with caplog.at_level(logging.WARNING):
        out = await rig.promoter.run()
    assert kinds(out) == ["error"] and "hunter2" not in out[0].detail
    assert "hunter2" not in caplog.text
    assert (await rig.store.get_auto_activation(act.id)).status == "watching"
    monkeypatch.setattr(rig.store, "call_stats", real)
    rig.clock.advance(minutes=121)
    assert kinds(await rig.promoter.run()) == ["confirmed"]
    assert await rig.active() == s.candidate_version


async def test_limits_edited_after_the_suggestion_are_the_ones_used(
    make_store: StoreFactory,
) -> None:
    rig = await build(make_store)
    s = await ready(rig)
    await set_mode(rig, limits={**LIMITS, "ceilings": {"amount": 200}})  # tighter than the scope
    assert kinds(await rig.promoter.run()) == ["outside_limits"]
    await set_mode(rig, limits={**LIMITS, "min_checks": 11})
    assert kinds(await rig.promoter.run()) == ["activated"]
    (act,) = await rig.store.list_auto_activations()
    assert act.authority["limits"]["min_checks"] == 11
    assert act.authority["limits"]["ceilings"] == {"amount": 300}
    assert (await rig.store.get_suggestion(s.id)).status == "accepted"
