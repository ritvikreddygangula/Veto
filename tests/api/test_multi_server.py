"""Two servers on one Postgres: a publish or rollback on one is followed by the other."""

import os
from collections.abc import AsyncIterator

import psycopg
import pytest

from veto.api.runtime import PolicyRuntime
from veto.engine import Call, Engine, RunState
from veto.policy import load_policies
from veto.state.postgres import PostgresStore

URL = os.environ.get("VETO_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="VETO_TEST_DATABASE_URL not set")

BLOCK_DELETE = """\
version: 1
policies:
  - id: no-delete
    tools: [delete_account]
    effect: block
    violation: "true"
    message: "Deleting accounts is off."
"""


@pytest.fixture
async def two() -> AsyncIterator[tuple[PolicyRuntime, PolicyRuntime, PostgresStore]]:
    assert URL
    stores = [PostgresStore(URL, max_size=3) for _ in range(2)]
    for s in stores:
        await s.open()  # migrates; the tables must exist before they are truncated
    async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
        await conn.execute(
            "TRUNCATE calls, runs, feedback, policy_activations,"
            " shadow_candidates, suggestions, auto_settings, auto_activations, policy_versions"
        )
    engine = Engine.from_policy_set(load_policies("policies"))
    a, b = PolicyRuntime(engine, stores[0]), PolicyRuntime(engine, stores[1])
    await a.sync()
    await b.sync()
    yield a, b, stores[0]
    for s in stores:
        await s.close()


def _decides(runtime: PolicyRuntime, tool: str = "delete_account") -> str:
    from datetime import UTC, datetime

    state = RunState("r", datetime.now(UTC), [], [])
    return runtime.engine.evaluate(Call("r", "", tool, {}), state, datetime.now(UTC)).decision


async def test_a_publish_on_one_server_is_followed_by_the_other(
    two: tuple[PolicyRuntime, PolicyRuntime, PostgresStore],
) -> None:
    a, b, _ = two
    start = a.engine.policy_version
    assert b.engine.policy_version == start
    version, _ = await a.publish(BLOCK_DELETE, "dana", start)
    assert _decides(a) == "block" and _decides(b) == "allow"  # b has not looked yet
    assert await b.refresh() is True
    assert (_decides(b), b.engine.policy_version) == ("block", version.version)
    assert await b.refresh() is False  # nothing changed

    await a.activate(start, version.version, "eli")  # roll back on a
    assert await b.refresh() is True
    assert (_decides(b), b.engine.policy_version) == ("allow", start)


async def test_a_stale_publish_from_the_other_server_loses(
    two: tuple[PolicyRuntime, PolicyRuntime, PostgresStore],
) -> None:
    from veto.state import ConflictError

    a, b, _ = two
    start = a.engine.policy_version
    await a.publish(BLOCK_DELETE, "dana", start)
    with pytest.raises(ConflictError):
        await b.publish(BLOCK_DELETE.replace("block", "warn"), "eli", start)


async def test_a_version_that_does_not_compile_is_skipped_not_served(
    two: tuple[PolicyRuntime, PolicyRuntime, PostgresStore],
) -> None:
    a, b, _store = two
    start = b.engine.policy_version
    assert URL
    async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
        await conn.execute(
            "INSERT INTO policy_versions VALUES ('sha256:broken', 'version: 1\npolicies: [', 'x',"
            " %s, now())",
            (start,),
        )
        await conn.execute(
            "INSERT INTO policy_activations (version, previous, actor, at)"
            " VALUES ('sha256:broken', %s, 'x', now())",
            (start,),
        )
    assert await b.refresh() is False  # logged, not raised
    assert b.engine.policy_version == start and _decides(b, "lookup_order") == "allow"
    assert await b.refresh() is False  # and not retried every tick
    good = (await a.activate(start, None, "eli")).version  # an admin fixes it by rolling back
    assert good == start and await b.refresh() is False  # b never left `start`
    version, _ = await a.publish(BLOCK_DELETE, "dana", start)
    assert await b.refresh() is True and b.engine.policy_version == version.version
