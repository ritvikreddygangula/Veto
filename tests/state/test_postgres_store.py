"""Postgres-only behavior: several pools on one run, outages, and the schema backstop."""

import asyncio
import os
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest

from veto.engine import Decision, RunState
from veto.state import CheckInput, Decided

URL = os.environ.get("VETO_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="VETO_TEST_DATABASE_URL not set")

from veto.state.postgres import PostgresStore  # noqa: E402


def _allow(_: RunState) -> Decided:
    return Decided(Decision("allow", [], "sha256:000000000000"), latency_us=1)


def _inp(run_id: str = "r1", args: dict[str, Any] | None = None) -> CheckInput:
    return CheckInput(run_id, "agent", "lookup", args or {}, None)


@pytest.fixture
async def stores() -> AsyncIterator[list[PostgresStore]]:
    assert URL
    made = [PostgresStore(URL, max_size=10) for _ in range(2)]
    for s in made:
        await s.open()
    async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
        await conn.execute(
            "TRUNCATE calls, runs, feedback, policy_activations,"
            " shadow_candidates, suggestions,"
            " auto_settings, auto_activations, policy_versions"
        )
    yield made
    for s in made:
        await s.close()


async def test_two_pools_on_one_run_keep_seq_contiguous(stores: list[PostgresStore]) -> None:
    # Two stores stand in for two server processes: only the row lock serializes them.
    a, b = stores
    results = await asyncio.gather(
        *((a if i % 2 else b).check(_inp(args={"i": i}), _allow) for i in range(50))
    )
    assert sorted(rec.seq for rec, _ in results) == list(range(1, 51))
    view = await a.get_run("r1")
    assert [c.seq for c in view.calls] == list(range(1, 51))
    assert sorted(c.args["i"] for c in view.calls) == list(range(50))


async def test_run_is_visible_from_another_pool(stores: list[PostgresStore]) -> None:
    a, b = stores
    rec, _ = await a.check(_inp(), _allow)
    await b.report_result(rec.call_id, "succeeded", {"ok": True})
    view = await a.get_run("r1")
    assert (view.calls[0].status, view.calls[0].result) == ("succeeded", {"ok": True})


async def test_open_twice_is_harmless(stores: list[PostgresStore]) -> None:
    await stores[0].open()
    await stores[0].ping()


async def test_ping_fails_after_close() -> None:
    assert URL
    store = PostgresStore(URL)
    await store.open()
    await store.close()
    with pytest.raises(Exception):  # noqa: B017 - any failure is the point
        await store.ping()


async def test_open_fails_fast_on_unreachable_database() -> None:
    store = PostgresStore(
        "postgresql://veto:veto@127.0.0.1:1/veto", open_timeout=1.0, connect_timeout=1
    )
    with pytest.raises(psycopg.OperationalError):
        await store.open()
    await store.close()


async def test_duplicate_seq_is_refused_by_the_schema(stores: list[PostgresStore]) -> None:
    rec, _ = await stores[0].check(_inp(), _allow)
    assert URL
    async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
        with pytest.raises(psycopg.errors.UniqueViolation):
            await conn.execute(
                "INSERT INTO calls (call_id, run_id, seq, tool, args, decision, policy_version,"
                " status, latency_us) VALUES ('call_dup', 'r1', %s, 't', '{}', 'allow', 'v',"
                " 'allowed', 1)",
                (rec.seq,),
            )


async def test_a_locked_run_does_not_starve_other_runs() -> None:
    # Another process holds run "busy" mid-check. Checks queued on it must not take every
    # pooled connection, or checks on unrelated runs time out.
    assert URL
    store = PostgresStore(URL, max_size=3)
    await store.open()
    async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as setup:
        await setup.execute(
            "TRUNCATE calls, runs, feedback, policy_activations,"
            " shadow_candidates, suggestions,"
            " auto_settings, auto_activations, policy_versions"
        )
    await store.check(_inp("busy"), _allow)
    holder = await psycopg.AsyncConnection.connect(URL)
    try:
        await holder.execute("SELECT 1 FROM runs WHERE run_id = 'busy' FOR UPDATE")
        queued = [asyncio.create_task(store.check(_inp("busy"), _allow)) for _ in range(6)]
        await asyncio.sleep(0.2)
        other, _ = await asyncio.wait_for(store.check(_inp("calm"), _allow), timeout=2.0)
        assert other.seq == 1
        await asyncio.wait_for(store.ping(), timeout=2.0)
    finally:
        await holder.rollback()
        await holder.close()
    results = await asyncio.gather(*queued)
    assert sorted(r.seq for r, _ in results) == list(range(2, 8))
    await store.close()


async def test_the_decision_and_its_feedback_happen_together(stores: list[PostgresStore]) -> None:
    from veto.feedback import Conditions, FeedbackEntry

    store = stores[0]
    held, _ = await store.check(
        _inp("r1"), lambda _s: Decided(Decision("require_approval", [], "v"), 1)
    )
    entry = FeedbackEntry(
        held.call_id,
        "r1",
        "agent",
        "t",
        {"x": 1},
        "v",
        [],
        "approved",
        "dana",
        "",
        "suggest",
        Conditions({}, {}, None),
    )
    assert URL
    async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
        # a row already holds this call id, so the feedback insert must fail
        await conn.execute(
            "INSERT INTO feedback (feedback_id, call_id, run_id, agent_id, tool, args,"
            " policy_version, violations, outcome, reviewer, reason, scope, conditions,"
            " learnable, created_at) VALUES ('f0', %s, 'r1', 'a', 't', '{}', 'v', '[]',"
            " 'approved', 'x', '', 'suggest', '{}', true, now())",
            (held.call_id,),
        )
    with pytest.raises(Exception):  # noqa: B017
        await store.decide_approval(held.call_id, "approved", "dana", "", entry)
    assert (await store.get_call(held.call_id)).status == "pending_approval"


async def test_the_stored_row_has_the_redacted_args_and_nothing_else(
    stores: list[PostgresStore],
) -> None:
    from veto.feedback import Conditions, FeedbackEntry

    store = stores[0]
    held, _ = await store.check(
        _inp("r1"), lambda _s: Decided(Decision("require_approval", [], "v"), 1)
    )
    entry = FeedbackEntry(
        held.call_id,
        "r1",
        "agent",
        "t",
        {"amount": 5},
        "v",
        [],
        "approved",
        "dana",
        "ok",
        "suggest",
        Conditions({}, {}, None),
    )
    await store.decide_approval(held.call_id, "approved", "dana", "ok", entry)
    assert URL
    async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
        cur = await conn.execute("SELECT row_to_json(f)::text FROM feedback f")
        (text,) = (await cur.fetchone()) or ("",)
    assert '"amount": 5' in text and "secret" not in text


async def test_a_second_store_sees_the_first_ones_active_version(
    stores: list[PostgresStore],
) -> None:
    from veto.state import PolicyVersion
    from veto.state.base import utc_now

    pv = PolicyVersion("sha256:abc", "version: 1\n", "dana", None, utc_now())
    published = await stores[0].publish_policy(pv, None)
    assert await stores[1].get_active_policy() == published
