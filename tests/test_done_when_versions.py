"""The done-when line of rule versions, pinned in one place, on both stores:
publish, check, roll back and check again give the expected decisions with no restart."""

import os
from collections.abc import AsyncIterator

import httpx
import pytest

from veto.api.app import create_app
from veto.api.runtime import PolicyRuntime
from veto.engine import Engine
from veto.policy import load_policies
from veto.state.base import Store
from veto.state.memory import MemoryStore

URL = os.environ.get("VETO_TEST_DATABASE_URL")
AUTH = {"Authorization": "Bearer tok"}
BLOCK_DELETE = (
    "version: 1\npolicies:\n  - id: no-delete\n    tools: [delete_account]\n    effect: block\n"
    '    violation: "true"\n    message: nope\n'
)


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
            await conn.execute(
                "TRUNCATE calls, runs, policy_activations,"
                " shadow_candidates, suggestions,"
                " auto_settings, auto_activations, policy_versions"
            )
    engine = Engine.from_policy_set(load_policies("policies"))
    app = create_app(engine, store, admin_token="tok", policy_poll_seconds=0)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c, store
    await store.close()


async def _check(api: httpx.AsyncClient, run: str) -> tuple[str, str]:
    resp = await api.post("/v1/check", json={"run_id": run, "tool": "delete_account", "args": {}})
    body = resp.json()
    return str(body["decision"]), str(body["policy_version"])


async def test_publish_check_roll_back_check(served: tuple[httpx.AsyncClient, Store]) -> None:
    api, store = served
    start = (await api.get("/v1/policies")).json()["version"]
    assert await _check(api, "a") == ("allow", start)
    body = {"policies": BLOCK_DELETE, "author": "dana", "parent": start}
    new = (await api.post("/v1/policies", headers=AUTH, json=body)).json()["version"]
    assert await _check(api, "b") == ("block", new)
    back = await api.post(f"/v1/policies/{start}/activate", headers=AUTH, json={"actor": "eli"})
    assert back.status_code == 200
    assert await _check(api, "c") == ("allow", start)
    acts = [(a.version, a.actor) for a in await store.list_activations()]
    assert acts == [(start, "eli"), (new, "dana"), (start, "seed")]


@pytest.mark.skipif(not URL, reason="VETO_TEST_DATABASE_URL not set")
async def test_a_second_server_on_the_same_database_follows() -> None:
    import psycopg

    from veto.state.postgres import PostgresStore

    assert URL
    one, two = PostgresStore(URL), PostgresStore(URL)
    await one.open()
    await two.open()
    async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
        await conn.execute(
            "TRUNCATE calls, runs, policy_activations,"
            " shadow_candidates, suggestions,"
            " auto_settings, auto_activations, policy_versions"
        )
    engine = Engine.from_policy_set(load_policies("policies"))
    try:
        first, second = PolicyRuntime(engine, one), PolicyRuntime(engine, two)
        await first.sync()
        await second.sync()
        published, _ = await first.publish(BLOCK_DELETE, "dana", engine.policy_version)
        assert await second.refresh() is True
        assert second.engine.policy_version == published.version
    finally:
        await one.close()
        await two.close()
