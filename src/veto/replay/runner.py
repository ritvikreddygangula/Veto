"""Replay traces through the engine and a store (spec section 14).

Each trace file gets its own store (a MemoryStore unless a factory is given), so the same
run_id in two files gives two independent runs. The store builds engine state with the
same code the server uses.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from veto.engine import Call, Engine, RunState, Violation
from veto.replay.traces import TraceLine
from veto.state.base import CheckInput, Decided, Store
from veto.state.memory import MemoryStore

BASE_TIME = datetime(2026, 1, 1, tzinfo=UTC)

StoreFactory = Callable[[Callable[[], datetime]], Awaitable[Store]]


@dataclass(frozen=True, slots=True)
class StepOutcome:
    trace: TraceLine
    decision: str
    violations: list[Violation]
    missing_policies: tuple[str, ...]

    @property
    def mismatch(self) -> bool:
        return self.decision != self.trace.expect or bool(self.missing_policies)


def step_time(trace: TraceLine) -> datetime:
    """The time a step happens: its `at`, or the base time plus one second per step."""
    return trace.at if trace.at is not None else BASE_TIME + timedelta(seconds=trace.step)


class _Clock:
    """A store clock the runner points at the step being replayed."""

    def __init__(self) -> None:
        self.now = BASE_TIME

    def __call__(self) -> datetime:
        return self.now


async def _memory_store(clock: Callable[[], datetime]) -> Store:
    return MemoryStore(clock=clock)


async def _replay_file(
    engine: Engine, traces: list[TraceLine], store_factory: StoreFactory
) -> list[StepOutcome]:
    clock = _Clock()
    store = await store_factory(clock)
    try:
        return await _replay_into(engine, traces, store, clock)
    finally:
        await store.close()


async def _replay_into(
    engine: Engine, traces: list[TraceLine], store: Store, clock: _Clock
) -> list[StepOutcome]:
    outcomes: list[StepOutcome] = []
    for trace in sorted(traces, key=lambda t: (t.run_id, t.step)):
        now = step_time(trace)
        clock.now = now
        call = Call(trace.run_id, "", trace.tool, trace.args, trace.context)

        def decide(state: RunState, call: Call = call, now: datetime = now) -> Decided:
            return Decided(engine.evaluate(call, state, now), 0)

        inp = CheckInput(trace.run_id, "", trace.tool, trace.args, None, trace.context)
        record, _ = await store.check(inp, decide)
        if record.decision == "allow":
            await store.report_result(record.call_id, "succeeded", trace.result)
        fired = {v.policy_id for v in record.violations}
        missing = tuple(p for p in trace.expect_policies or () if p not in fired)
        outcomes.append(StepOutcome(trace, record.decision, list(record.violations), missing))
    return outcomes


async def replay(
    engine: Engine, traces: list[TraceLine], *, store_factory: StoreFactory = _memory_store
) -> list[StepOutcome]:
    """Replay every trace. Outcomes come back ordered by (file, run_id, step).

    `store_factory(clock)` builds a fresh, empty store for each trace file; replay closes it.
    """
    by_file: dict[str, list[TraceLine]] = {}
    for trace in traces:
        by_file.setdefault(trace.file, []).append(trace)
    outcomes: list[StepOutcome] = []
    for file in sorted(by_file):
        outcomes.extend(await _replay_file(engine, by_file[file], store_factory))
    return outcomes


def replay_sync(engine: Engine, traces: list[TraceLine]) -> list[StepOutcome]:
    return asyncio.run(replay(engine, traces))
