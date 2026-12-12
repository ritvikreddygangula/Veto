"""The shadow candidate slot over HTTP, on the real engine and MemoryStore (D-043)."""

from collections.abc import AsyncIterator

import httpx
import pytest

from veto.api.app import create_app
from veto.api.runtime import PolicyRuntime
from veto.engine import Engine
from veto.state import MemoryStore, PolicyVersion, utc_now

TOKEN = "admin-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
BLOCK_DELETE = (
    "version: 1\npolicies:\n  - id: no-delete\n    tools: [delete_account]\n    effect: block\n"
    '    violation: "true"\n    message: nope\n'
)


class Rig:
    def __init__(self, api: httpx.AsyncClient, store: MemoryStore, engine: Engine) -> None:
        self.api, self.store, self.engine = api, store, engine
        self.start = engine.policy_version

    async def other(self) -> str:
        """Publish a second version, then roll back so it is stored but not active."""
        body = {"policies": BLOCK_DELETE, "author": "dana", "parent": self.start}
        new = (await self.api.post("/v1/policies", headers=AUTH, json=body)).json()["version"]
        back = await self.api.post(
            f"/v1/policies/{self.start}/activate", headers=AUTH, json={"actor": "dana"}
        )
        assert back.status_code == 200
        return str(new)

    async def set(self, version: str | None) -> httpx.Response:
        return await self.api.post(
            "/v1/shadow", headers=AUTH, json={"version": version, "actor": "dana"}
        )

    async def candidate(self) -> str | None:
        got = await self.api.get("/v1/shadow", headers=AUTH)
        assert got.status_code == 200
        value = got.json()["candidate"]
        return None if value is None else str(value)


@pytest.fixture
async def rig(engine: Engine) -> AsyncIterator[Rig]:
    store = MemoryStore()
    app = create_app(engine, store, admin_token=TOKEN, policy_poll_seconds=0)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://t") as c,
    ):
        yield Rig(c, store, engine)


async def test_set_a_candidate_and_see_it(rig: Rig) -> None:
    other = await rig.other()
    resp = await rig.set(other)
    assert resp.status_code == 200 and resp.json() == {"candidate": other}
    assert await rig.candidate() == other
    assert (await rig.api.get("/v1/shadow", headers=AUTH)).json()["active"] == rig.start


async def test_the_active_version_cannot_be_the_candidate(rig: Rig) -> None:
    await rig.other()
    resp = await rig.set(rig.start)
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "invalid_policies"
    assert await rig.candidate() is None


async def test_an_unknown_version_is_404_and_changes_nothing(rig: Rig) -> None:
    other = await rig.other()
    await rig.set(other)
    resp = await rig.set("sha256:000000000000")
    assert resp.status_code == 404
    assert await rig.candidate() == other


async def test_a_stored_version_that_does_not_compile_is_refused(rig: Rig) -> None:
    bad = PolicyVersion("sha256:badbadbadbad", "version: 1\npolicies: [", "x", None, utc_now())
    await rig.store.publish_policy(bad, rig.start)  # active now; switch back
    await rig.api.post(f"/v1/policies/{rig.start}/activate", headers=AUTH, json={"actor": "dana"})
    resp = await rig.set(bad.version)
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "invalid_policies"
    assert await rig.candidate() is None


async def test_null_clears_the_candidate(rig: Rig) -> None:
    other = await rig.other()
    await rig.set(other)
    resp = await rig.set(None)
    assert resp.status_code == 200 and resp.json() == {"candidate": None}
    assert await rig.candidate() is None


async def test_the_routes_need_the_admin_token(rig: Rig) -> None:
    assert (await rig.api.get("/v1/shadow")).status_code == 401
    resp = await rig.api.post("/v1/shadow", json={"version": None, "actor": "dana"})
    assert resp.status_code == 401


async def test_a_bad_body_is_400(rig: Rig) -> None:
    resp = await rig.api.post("/v1/shadow", headers=AUTH, json={"actor": "dana"})
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "invalid_request"


async def test_activating_the_candidate_clears_the_slot(rig: Rig) -> None:
    other = await rig.other()
    await rig.set(other)
    await rig.api.post(f"/v1/policies/{other}/activate", headers=AUTH, json={"actor": "eli"})
    assert await rig.candidate() is None


async def test_a_second_server_follows_the_candidate(rig: Rig) -> None:
    other = await rig.other()
    await rig.set(other)
    follower = PolicyRuntime(rig.engine, rig.store)
    await follower.sync()
    await follower.refresh()
    assert follower.candidate is not None and follower.candidate.policy_version == other
    await rig.set(None)
    await follower.refresh()
    assert follower.candidate is None
