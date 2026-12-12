"""The done-when line of shadow testing, on both stores: a candidate with a raised approval
threshold shows exactly the expected disagreements on replayed traffic, and nothing else."""

import os
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import parse_policies
from veto.state.base import Store
from veto.state.memory import MemoryStore

URL = os.environ.get("VETO_TEST_DATABASE_URL")
ADMIN = {"Authorization": "Bearer adm"}


def _rules(limit: int) -> str:
    return f"""\
version: 1
policies:
  - id: refund-held
    description: refunds above the limit are held
    tools: [refund]
    effect: require_approval
    violation: "call.args.amount > {limit}"
    message: held
"""


AMOUNTS = [50, 100, 150, 400, 500, 600]

Make = Callable[[], Awaitable[tuple[httpx.AsyncClient, Store, str]]]


@pytest.fixture(params=["memory", "postgres"])
async def served(request: pytest.FixtureRequest) -> AsyncIterator[Make]:
    stores: list[Store] = []
    contexts: list[Any] = []

    async def make() -> tuple[httpx.AsyncClient, Store, str]:
        store: Store
        if request.param == "memory":
            store = MemoryStore()
        else:
            if not URL:
                pytest.skip("VETO_TEST_DATABASE_URL not set")
            import psycopg

            from veto.state.postgres import PostgresStore

            store = PostgresStore(URL)
            await store.open()  # migrates; the tables must exist before they are truncated
            async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
                await conn.execute(
                    "TRUNCATE calls, runs, feedback, policy_activations,"
                    " shadow_candidates, suggestions,"
                    " auto_settings, auto_activations, policy_versions"
                )
        engine = Engine.from_policy_set(parse_policies(_rules(100), "a.yaml"))
        app = create_app(engine, store, admin_token="adm", policy_poll_seconds=0)
        ctx = app.router.lifespan_context(app)
        await ctx.__aenter__()
        contexts.append(ctx)
        stores.append(store)
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        client = httpx.AsyncClient(transport=transport, base_url="http://t")
        return client, store, engine.policy_version

    yield make
    for ctx in contexts:
        await ctx.__aexit__(None, None, None)


async def _drive(api: httpx.AsyncClient) -> list[dict[str, Any]]:
    out = []
    for i, amount in enumerate(AMOUNTS):
        resp = await api.post(
            "/v1/check", json={"run_id": f"r{i}", "tool": "refund", "args": {"amount": amount}}
        )
        out.append(resp.json())
    resp = await api.post("/v1/check", json={"run_id": "other", "tool": "lookup", "args": {}})
    out.append(resp.json())
    return out


async def test_a_raised_threshold_shows_exactly_the_expected_disagreements(served: Make) -> None:
    # A run with no candidate: what every call decides today.
    api, store, _ = await served()
    async with api:
        baseline = await _drive(api)
    # The same traffic with the candidate (limit 500) shadowing.
    api, store, start = await served()
    async with api:
        body = {"policies": _rules(500), "author": "dana", "parent": start}
        cand = (await api.post("/v1/policies", headers=ADMIN, json=body)).json()["version"]
        await api.post(f"/v1/policies/{start}/activate", headers=ADMIN, json={"actor": "dana"})
        set_ = await api.post("/v1/shadow", headers=ADMIN, json={"version": cand, "actor": "dana"})
        assert set_.status_code == 200
        shadowed = await _drive(api)
        report = (await api.get("/v1/shadow", headers=ADMIN)).json()["report"]

        # Nothing about the answers changed.
        strip = ("call_id", "latency_us")
        assert [{k: v for k, v in r.items() if k not in strip} for r in shadowed] == [
            {k: v for k, v in r.items() if k not in strip} for r in baseline
        ]
        # 7 checks; amounts 150, 400 and 500 are held today and allowed by the candidate
        # (the candidate holds only above 500), nothing else differs.
        assert report["checks"] == 7 and report["disagreements"] == 3
        assert report["by_rule"] == {"refund-held": 3}
        assert report["by_change"] == {"require_approval -> allow": 3}
        assert sorted(s["run_id"] for s in report["samples"]) == ["r2", "r3", "r4"]
        assert report["truncated"] is False
        # And the stored calls kept the active decision.
        for run, expect in (("r2", "require_approval"), ("r5", "require_approval")):
            (call,) = (await store.get_run(run)).calls
            assert call.decision == expect
