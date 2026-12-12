"""The three "done when" lines of approval feedback, pinned in one place, on both stores."""

import os
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import load_policies
from veto.state.base import Store
from veto.state.memory import MemoryStore

URL = os.environ.get("VETO_TEST_DATABASE_URL")
AUTH = {"Authorization": "Bearer tok"}
SECRET = "4111-SECRET-NUMBER"


@pytest.fixture(params=["memory", "postgres"])
async def served(request: pytest.FixtureRequest) -> AsyncIterator[tuple[httpx.AsyncClient, Store]]:
    store: Store
    if request.param == "memory":
        store = MemoryStore()
    else:
        if not URL:
            pytest.skip("VETO_TEST_DATABASE_URL not set")
        import psycopg

        from veto.state.postgres import PostgresStore

        store = PostgresStore(URL)
        await store.open()
        async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
            await conn.execute("TRUNCATE calls, runs, feedback")
    engine = Engine.from_policy_set(load_policies("policies"))
    app = create_app(engine, store, admin_token="tok", feedback_redact=("card.number",))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c, store
    await store.close()


async def _held(api: httpx.AsyncClient, run: str) -> str:
    first = await api.post(
        "/v1/check",
        json={"run_id": run, "agent_id": "bot", "tool": "lookup_order", "args": {"order_id": "A"}},
    )
    done = {"status": "succeeded", "result": {"order_id": "A"}}
    await api.post(f"/v1/calls/{first.json()['call_id']}/result", json=done)
    args = {"order_id": "A", "amount": 250, "card": {"number": SECRET, "last4": "1111"}}
    held = await api.post(
        "/v1/check",
        json={"run_id": run, "agent_id": "bot", "tool": "issue_refund", "args": args},
    )
    return str(held.json()["call_id"])


async def test_each_scope_round_trips_redacted_and_this_call_is_not_for_learning(
    served: tuple[httpx.AsyncClient, Store],
) -> None:
    api, store = served
    bodies: dict[str, dict[str, Any]] = {
        "this_call": {"scope": "this_call"},
        "category": {
            "scope": "category",
            "conditions": {"arg_max": {"amount": 300}, "agent_id": "bot"},
        },
        "suggest": {"scope": "suggest"},
    }
    ids = {}
    for scope, body in bodies.items():
        ids[scope] = await _held(api, f"run-{scope}")
        resp = await api.post(
            f"/v1/calls/{ids[scope]}/approve",
            headers=AUTH,
            json={"reviewer": "dana", "reason": "ok", **body},
        )
        assert resp.status_code == 200
    rows = {r.entry.scope: r for r in await store.list_feedback()}
    assert set(rows) == set(bodies)
    for scope, row in rows.items():
        assert row.entry.call_id == ids[scope]
        assert row.entry.args["card"] == {"last4": "1111"}  # round trip, redacted
        assert row.entry.learnable is (scope != "this_call")
    assert rows["category"].entry.conditions.to_json() == bodies["category"]["conditions"] | {
        "arg_max": {"amount": 300.0}
    }
    assert SECRET not in (await api.get("/v1/feedback", headers=AUTH)).text


@pytest.mark.skipif(not URL, reason="VETO_TEST_DATABASE_URL not set")
async def test_the_secret_is_not_anywhere_in_the_feedback_table_text() -> None:
    import psycopg

    from veto.state.postgres import PostgresStore

    assert URL
    store = PostgresStore(URL)
    await store.open()
    async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
        await conn.execute("TRUNCATE calls, runs, feedback")
    engine = Engine.from_policy_set(load_policies("policies"))
    app = create_app(engine, store, admin_token="tok", feedback_redact=("card.number",))
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as api:
            call_id = await _held(api, "raw")
            body = {"reviewer": "d", "scope": "suggest"}
            await api.post(f"/v1/calls/{call_id}/approve", headers=AUTH, json=body)
        async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
            cur = await conn.execute("SELECT string_agg(row_to_json(f)::text, ' ') FROM feedback f")
            (text,) = (await cur.fetchone()) or ("",)
            cur = await conn.execute("SELECT count(*) FROM feedback")
            (count,) = (await cur.fetchone()) or (0,)
        assert count == 1 and text and SECRET not in text and "1111" in text
    finally:
        await store.close()
