"""A store factory fixture so the contract suite runs against every store (spec section 17)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Any

import pytest

from veto.state import MemoryStore, Store, utc_now

StoreFactory = Callable[..., Awaitable[Store]]


@pytest.fixture(params=["memory", "postgres"], ids=["memory", "postgres"])
async def make_store(request: pytest.FixtureRequest) -> AsyncIterator[StoreFactory]:
    if request.param == "memory":

        async def memory_factory(clock: Callable[[], datetime] = utc_now) -> Store:
            return MemoryStore(clock=clock)

        yield memory_factory
        return

    url = os.environ.get("VETO_TEST_DATABASE_URL")
    if not url:
        pytest.skip("VETO_TEST_DATABASE_URL not set")
    import psycopg

    from veto.state.postgres import PostgresStore

    created: list[Any] = []

    async def postgres_factory(clock: Callable[[], datetime] = utc_now) -> Store:
        store = PostgresStore(url, clock=clock, min_size=1, max_size=10)
        await store.open()
        created.append(store)
        async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
            await conn.execute(
                "TRUNCATE calls, runs, feedback, policy_activations, "
                "shadow_candidates, suggestions, auto_settings, auto_activations, policy_versions"
            )
        return store

    try:
        yield postgres_factory
    finally:
        for store in created:
            await store.close()
