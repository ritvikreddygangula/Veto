"""The same traces must give the same decisions on every store (Part 5 acceptance)."""

import os
from collections.abc import AsyncIterator, Callable
from datetime import datetime

import psycopg
import pytest

from veto.engine import Engine
from veto.policy import load_policies
from veto.replay.runner import StepOutcome, StoreFactory, replay
from veto.replay.traces import load_traces
from veto.state import MemoryStore, Store

URL = os.environ.get("VETO_TEST_DATABASE_URL")


async def _memory(clock: Callable[[], datetime]) -> Store:
    return MemoryStore(clock=clock)


async def test_replay_accepts_a_store_factory() -> None:
    engine = Engine.from_policy_set(load_policies("policies"))
    traces = load_traces("testdata/traces/handwritten")
    made: list[Store] = []

    async def factory(clock: Callable[[], datetime]) -> Store:
        store = await _memory(clock)
        made.append(store)
        return store

    outcomes = await replay(engine, traces, store_factory=factory)
    assert len(outcomes) == len(traces)
    assert len(made) == len({t.file for t in traces})


@pytest.fixture
async def postgres_factory() -> AsyncIterator[StoreFactory]:
    if not URL:
        pytest.skip("VETO_TEST_DATABASE_URL not set")
    from veto.state.postgres import PostgresStore

    made: list[PostgresStore] = []

    async def factory(clock: Callable[[], datetime]) -> Store:
        assert URL
        store = PostgresStore(URL, clock=clock)
        await store.open()
        async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
            await conn.execute("TRUNCATE calls, runs")
        made.append(store)
        return store

    yield factory
    for store in made:
        await store.close()


async def test_both_stores_give_the_same_decisions(postgres_factory: StoreFactory) -> None:
    engine = Engine.from_policy_set(load_policies("policies"))
    traces = load_traces("testdata/traces")
    on_memory = await replay(engine, traces)
    on_postgres = await replay(engine, traces, store_factory=postgres_factory)

    def key(outcomes: list[StepOutcome]) -> list[tuple[str, int, str, list[str]]]:
        return [
            (o.trace.file, o.trace.line, o.decision, sorted(v.policy_id for v in o.violations))
            for o in outcomes
        ]

    assert key(on_postgres) == key(on_memory)
    assert len(on_memory) == len(traces) > 40
