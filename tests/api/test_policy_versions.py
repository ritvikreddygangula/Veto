"""Publish, check, roll back and check again, over HTTP on the real engine and MemoryStore."""

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.api.runtime import PolicyRuntime, PublishError
from veto.engine import Engine
from veto.policy import load_policies
from veto.state import ConflictError, MemoryStore

TOKEN = "admin-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}

BLOCK_DELETE = """\
version: 1
policies:
  - id: no-delete
    tools: [delete_account]
    effect: block
    violation: "true"
    message: "Deleting accounts is off."
"""
LOCKED_RULE = """\
version: 1
policies:
  - id: no-delete
    tools: [delete_account]
    effect: block
    violation: "true"
    message: "Deleting accounts is off."
    locked: true
"""
UNLOCKED_OTHER = """\
version: 1
policies:
  - id: no-delete
    tools: [delete_account]
    effect: warn
    violation: "true"
    message: "Deleting accounts is off."
"""


@pytest.fixture
async def api(engine: Engine) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(engine, MemoryStore(), admin_token=TOKEN, policy_poll_seconds=0)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
        yield c


async def _active(api: httpx.AsyncClient) -> str:
    resp = await api.get("/v1/policies/versions", headers=AUTH)
    assert resp.status_code == 200
    return str(resp.json()["active"])


async def _publish(
    api: httpx.AsyncClient, text: str, parent: str | None = None, author: str = "dana"
) -> httpx.Response:
    parent = parent or await _active(api)
    body = {"policies": text, "author": author, "parent": parent}
    return await api.post("/v1/policies", headers=AUTH, json=body)


async def _decision(api: httpx.AsyncClient, run: str = "r1", tool: str = "delete_account") -> Any:
    resp = await api.post("/v1/check", json={"run_id": run, "tool": tool, "args": {}})
    assert resp.status_code == 200
    return resp.json()


async def test_publish_check_roll_back_check_with_no_restart(api: httpx.AsyncClient) -> None:
    start = await _active(api)
    before = await _decision(api, "a")
    assert (before["decision"], before["policy_version"]) == ("allow", start)

    resp = await _publish(api, BLOCK_DELETE)
    assert resp.status_code == 200
    new = resp.json()
    assert new["parent"] == start and new["author"] == "dana" and new["rules"] == 1
    assert await _active(api) == new["version"]
    after = await _decision(api, "b")
    assert (after["decision"], after["policy_version"]) == ("block", new["version"])
    live = (await api.get("/v1/policies")).json()
    assert live["version"] == new["version"] and [p["id"] for p in live["policies"]] == [
        "no-delete"
    ]

    back = await api.post(
        f"/v1/policies/{start}/activate",
        headers=AUTH,
        json={"actor": "eli", "expected_active": new["version"]},
    )
    assert back.status_code == 200
    again = await _decision(api, "c")
    assert (again["decision"], again["policy_version"]) == ("allow", start)
    assert (await api.get("/v1/policies")).json()["version"] == start


async def test_the_starting_rules_are_published_as_the_first_version(
    api: httpx.AsyncClient, engine: Engine
) -> None:
    await _active(api)
    versions = (await api.get("/v1/policies/versions", headers=AUTH)).json()["versions"]
    assert [v["version"] for v in versions] == [engine.policy_version]
    assert versions[0]["author"] == "seed" and versions[0]["parent"] is None
    assert versions[0]["rules"] == len(engine.policies)


async def test_a_version_can_be_read_back_with_its_content(api: httpx.AsyncClient) -> None:
    new = (await _publish(api, BLOCK_DELETE)).json()
    got = (await api.get(f"/v1/policies/{new['version']}", headers=AUTH)).json()
    assert got["version"] == new["version"] and "no-delete" in got["content"]
    assert (await api.get("/v1/policies/sha256:nope", headers=AUTH)).status_code == 404


@pytest.mark.parametrize(
    "text",
    [
        "version: 1\npolicies:\n  - id: x\n    tools: [t]\n    effect: block\n"
        '    violation: "call.args.x >"\n    message: m\n',  # does not compile
        "version: 1\npolicies: []\n",  # empty: would allow everything
        BLOCK_DELETE + BLOCK_DELETE.split("policies:\n")[1],  # duplicate id
        "version: 1\npolicies: [",
        "just text",
        "",
    ],
)
async def test_a_set_that_cannot_be_used_stores_nothing(api: httpx.AsyncClient, text: str) -> None:
    start = await _active(api)
    resp = await _publish(api, text, start)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_policies"
    assert await _active(api) == start
    assert len((await api.get("/v1/policies/versions", headers=AUTH)).json()["versions"]) == 1
    assert (await _decision(api, "z"))["policy_version"] == start


async def test_a_stale_parent_is_409_and_changes_nothing(api: httpx.AsyncClient) -> None:
    start = await _active(api)
    assert (await _publish(api, BLOCK_DELETE, start)).status_code == 200
    stale = await _publish(api, UNLOCKED_OTHER, start)
    assert stale.status_code == 409
    versions = (await api.get("/v1/policies/versions", headers=AUTH)).json()["versions"]
    assert len(versions) == 2


async def test_two_publishes_on_one_parent_give_one_200_and_one_409(
    api: httpx.AsyncClient,
) -> None:
    start = await _active(api)
    first, second = await asyncio.gather(
        _publish(api, BLOCK_DELETE, start), _publish(api, UNLOCKED_OTHER, start)
    )
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    assert len((await api.get("/v1/policies/versions", headers=AUTH)).json()["versions"]) == 2


async def test_publishing_text_that_already_exists_reactivates_it(api: httpx.AsyncClient) -> None:
    start = await _active(api)
    one = (await _publish(api, BLOCK_DELETE, start)).json()
    assert (
        await api.post(f"/v1/policies/{start}/activate", headers=AUTH, json={"actor": "x"})
    ).status_code == 200
    again = await _publish(api, BLOCK_DELETE, start)
    assert again.status_code == 200 and again.json()["version"] == one["version"]
    assert await _active(api) == one["version"]
    assert len((await api.get("/v1/policies/versions", headers=AUTH)).json()["versions"]) == 2


async def test_activating_an_unknown_or_stale_version(api: httpx.AsyncClient) -> None:
    start = await _active(api)
    new = (await _publish(api, BLOCK_DELETE, start)).json()["version"]
    nope = await api.post("/v1/policies/sha256:nope/activate", headers=AUTH, json={"actor": "x"})
    assert nope.status_code == 404
    stale = await api.post(
        f"/v1/policies/{start}/activate",
        headers=AUTH,
        json={"actor": "x", "expected_active": start},
    )
    assert stale.status_code == 409
    assert await _active(api) == new


@pytest.mark.parametrize("path", ["/v1/policies/..", "/v1/policies/a%2Fb", "/v1/policies/%00"])
async def test_odd_version_ids_are_404_not_a_traversal(api: httpx.AsyncClient, path: str) -> None:
    assert (await api.get(path, headers=AUTH)).status_code == 404


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/v1/policies"),
        ("GET", "/v1/policies/versions"),
        ("GET", "/v1/policies/sha256:x"),
        ("POST", "/v1/policies/sha256:x/activate"),
    ],
)
async def test_the_version_routes_need_the_admin_token(
    api: httpx.AsyncClient, engine: Engine, method: str, path: str
) -> None:
    assert (await api.request(method, path, json={})).status_code == 401
    assert (
        await api.request(method, path, headers={"Authorization": "Bearer x"}, json={})
    ).status_code == 401
    assert (await api.get("/v1/policies")).status_code == 200  # the live rules stay open
    app = create_app(engine, MemoryStore())
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as open_api:
        assert (await open_api.request(method, path, headers=AUTH, json={})).status_code == 503


@pytest.mark.parametrize(
    "body",
    [{}, {"policies": BLOCK_DELETE}, {"policies": 5, "author": "a", "parent": "p"},
     {"policies": BLOCK_DELETE, "author": "", "parent": "p"},
     {"policies": BLOCK_DELETE, "author": "a", "parent": "p", "extra": 1}],
)  # fmt: skip
async def test_bad_publish_bodies_are_400(api: httpx.AsyncClient, body: dict[str, Any]) -> None:
    assert (await api.post("/v1/policies", headers=AUTH, json=body)).status_code == 400


async def test_a_body_over_the_limit_is_413_and_nothing_changes(api: httpx.AsyncClient) -> None:
    start = await _active(api)
    big = BLOCK_DELETE + "# " + "x" * 1_100_000
    resp = await _publish(api, big, start)
    assert resp.status_code == 413
    assert await _active(api) == start


# --- locked rules ---


async def test_a_human_may_change_a_locked_rule_and_is_told(api: httpx.AsyncClient) -> None:
    start = await _active(api)
    locked = (await _publish(api, LOCKED_RULE, start)).json()
    assert locked["locked_changed"] == []  # the starter had no locked rules
    resp = await _publish(api, UNLOCKED_OTHER, locked["version"])
    assert resp.status_code == 200 and resp.json()["locked_changed"] == ["no-delete"]


async def test_a_learner_cannot_change_or_remove_a_locked_rule(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    store = MemoryStore()
    runtime = PolicyRuntime(engine, store)
    await runtime.sync()
    first, _ = await runtime.publish(LOCKED_RULE, "dana", engine.policy_version)
    for text in (
        UNLOCKED_OTHER,
        "version: 1\npolicies:\n  - id: other\n    tools: [t]\n"
        '    effect: block\n    violation: "true"\n    message: m\n',
    ):
        with pytest.raises(PublishError, match="locked"):
            await runtime.publish(text, "bot", first.version, actor="learner")
    assert (await store.get_active_policy()) == first
    assert runtime.engine.policy_version == first.version
    # adding an unlocked rule next to the locked one is fine for a learner
    plus = (
        LOCKED_RULE
        + '  - id: extra\n    tools: [t]\n    effect: warn\n    violation: "true"\n    message: m\n'
    )
    version, locked = await runtime.publish(plus, "bot", first.version, actor="learner")
    assert locked == [] and runtime.engine.policy_version == version.version


# --- the runtime ---


async def test_sync_seeds_an_empty_store_once(engine: Engine) -> None:
    store = MemoryStore()
    runtime = PolicyRuntime(engine, store)
    await runtime.sync()
    await runtime.sync()
    seeded = await store.get_active_policy()
    assert seeded is not None and seeded.version == engine.policy_version
    assert seeded.author == "seed" and len(await store.list_policy_versions()) == 1
    assert load_policies("policies").version == seeded.version


async def test_a_restart_after_a_rollback_keeps_the_stored_version(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    store = MemoryStore()
    first = PolicyRuntime(engine, store)
    await first.sync()
    block, _ = await first.publish(BLOCK_DELETE, "dana", engine.policy_version)
    # a new process starts from the old files, but the store's active version is `block`
    second = PolicyRuntime(engine, store)
    with caplog.at_level(logging.WARNING, logger="veto.api"):
        await second.sync()
    assert second.engine.policy_version == block.version
    assert any("differ" in r.getMessage() for r in caplog.records)


async def test_a_publish_can_be_refused_before_any_write(engine: Engine) -> None:
    store = MemoryStore()
    runtime = PolicyRuntime(engine, store)
    await runtime.sync()
    with pytest.raises(PublishError):
        await runtime.publish("version: 1\npolicies: []\n", "dana", engine.policy_version)
    with pytest.raises(ConflictError):
        await runtime.publish(BLOCK_DELETE, "dana", "sha256:stale")
    assert runtime.engine.policy_version == engine.policy_version


class SlowStore(MemoryStore):
    """A store whose check waits, so a publish can land while a check is in flight."""

    def __init__(self) -> None:
        super().__init__()
        self.gate = asyncio.Event()
        self.waiting = asyncio.Event()

    async def check(self, inp: Any, decide: Any) -> Any:
        self.waiting.set()
        await self.gate.wait()
        return await super().check(inp, decide)


async def test_a_check_in_flight_during_a_publish_reports_the_rules_that_decided_it(
    engine: Engine,
) -> None:
    store = SlowStore()
    app = create_app(engine, store, admin_token=TOKEN, policy_poll_seconds=0)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as api:
        start = await _active(api)
        pending = asyncio.create_task(_decision(api, "slow"))
        await store.waiting.wait()  # the check has started with the old rules
        store.waiting.clear()
        publish = asyncio.create_task(_publish(api, BLOCK_DELETE, start))
        await asyncio.sleep(0.05)
        store.gate.set()
        old = await pending
        assert (await publish).status_code == 200
        assert (old["decision"], old["policy_version"]) == ("allow", start)
        new = await _decision(api, "after")
        assert new["decision"] == "block" and new["policy_version"] != start
