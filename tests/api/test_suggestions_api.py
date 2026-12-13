"""Suggested rule changes are stored for review and checked again by the server (D-047, D-049)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import parse_policies
from veto.state import AutoSetting, MemoryStore

ADMIN = {"Authorization": "Bearer adm"}

ACTIVE = """\
version: 1
policies:
  - id: refund-held
    description: large refunds are held
    tools: [refund]
    effect: require_approval
    violation: "call.args.amount > 100"
    message: held
  - id: no-wipe
    description: never wipe
    tools: [wipe]
    effect: block
    violation: "true"
    message: "never"
    locked: true
"""
SCOPE = {"tool": "refund", "equals": {"category": "damaged"}, "max": {}, "facts": {}}
PASSED = {"passed": True, "checks": [{"name": "compiles", "passed": True, "detail": "ok"}]}


def _narrowed() -> str:
    old = '"call.args.amount > 100"'
    new = (
        "'(call.args.amount > 100) && !(has(call.args.category) && "
        'call.args.category == "damaged")\''
    )
    return ACTIVE.replace(old, new)


class Rig:
    def __init__(self, api: httpx.AsyncClient, store: MemoryStore, start: str) -> None:
        self.api, self.store, self.start = api, store, start

    def body(self, **over: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "template": "narrow",
            "tool": "refund",
            "rule_id": "refund-held",
            "base_version": self.start,
            "content": _narrowed(),
            "scope": SCOPE,
            "reason": "3 agreeing decisions by dana",
            "feedback_ids": ["f1", "f2", "f3"],
            "gates": PASSED,
            "author": "veto-cli",
        }
        base.update(over)
        return base

    async def create(self, **over: Any) -> httpx.Response:
        if await self.store.get_auto_setting("refund") is None:  # no setting means manual (D-051)
            await self.store.set_auto_setting(
                AutoSetting("refund", "suggest", {}, "dana", datetime(2000, 1, 1, tzinfo=UTC))
            )
        return await self.post(over)

    async def post(self, over: dict[str, Any]) -> httpx.Response:
        return await self.api.post("/v1/suggestions", headers=ADMIN, json=self.body(**over))


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    store = MemoryStore()
    engine = Engine.from_policy_set(parse_policies(ACTIVE, "a.yaml"))
    app = create_app(engine, store, admin_token="adm", policy_poll_seconds=0)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://t") as c,
    ):
        yield Rig(c, store, engine.policy_version)


def _code(resp: httpx.Response) -> str:
    return str(resp.json()["error"]["code"])


async def test_a_valid_suggestion_is_stored_as_proposed(rig: Rig) -> None:
    resp = await rig.create()
    assert resp.status_code == 201
    s = resp.json()
    assert (s["status"], s["stale"], s["template"], s["rule_id"]) == (
        "proposed",
        False,
        "narrow",
        "refund-held",
    )
    assert s["base_version"] == rig.start and s["author"] == "veto-cli"
    assert s["candidate_version"] == parse_policies(_narrowed()).version
    assert s["scope"] == SCOPE and s["feedback_ids"] == ["f1", "f2", "f3"]
    assert s["gates"] == PASSED and s["created_at"].endswith("Z")
    assert s["decided_by"] is None and s["accepted_version"] is None
    stored = await rig.store.get_policy_version(s["candidate_version"])
    assert "damaged" in stored.content  # stored, readable, not active
    assert (await rig.store.get_active_policy()).version == rig.start  # type: ignore[union-attr]


async def test_failed_gates_are_refused(rig: Rig) -> None:
    bad = {"passed": False, "checks": [{"name": "traces", "passed": False, "detail": "x"}]}
    resp = await rig.create(gates=bad)
    assert (resp.status_code, _code(resp)) == (400, "invalid_request")
    assert (await rig.api.get("/v1/suggestions", headers=ADMIN)).json()["suggestions"] == []


async def test_content_that_does_not_compile_is_refused(rig: Rig) -> None:
    resp = await rig.create(content="version: 1\npolicies: [oops")
    assert (resp.status_code, _code(resp)) == (400, "invalid_policies")


async def test_a_change_to_two_rules_is_refused(rig: Rig) -> None:
    two = _narrowed().replace("never wipe", "never ever wipe")
    resp = await rig.create(content=two)
    assert resp.status_code == 400 and "one rule" in resp.json()["error"]["message"]


async def test_no_change_is_refused(rig: Rig) -> None:
    resp = await rig.create(content=ACTIVE)
    assert resp.status_code == 400 and "one rule" in resp.json()["error"]["message"]


async def test_a_locked_rule_cannot_be_suggested(rig: Rig) -> None:
    resp = await rig.create(content=ACTIVE.replace("never wipe", "wipe is fine"))
    assert resp.status_code == 400 and "locked" in resp.json()["error"]["message"]


async def test_a_base_that_is_not_active_is_stale(rig: Rig) -> None:
    resp = await rig.create(base_version="sha256:000000000000")
    assert (resp.status_code, _code(resp)) == (409, "stale_suggestion")


async def test_the_same_change_twice_is_already_suggested(rig: Rig) -> None:
    assert (await rig.create()).status_code == 201
    again = await rig.create(reason="different words")
    assert (again.status_code, _code(again)) == (409, "already_suggested")


async def test_list_and_show(rig: Rig) -> None:
    made = (await rig.create()).json()
    listed = (await rig.api.get("/v1/suggestions", headers=ADMIN)).json()["suggestions"]
    assert [s["id"] for s in listed] == [made["id"]]
    shown = await rig.api.get(f"/v1/suggestions/{made['id']}", headers=ADMIN)
    body = shown.json()
    assert body.pop("shadow") == {
        "checks": 0,
        "disagreements": 0,
        "unexpected": 0,
        "truncated": False,
        "minimum": 20,
        "clean": False,
    }
    assert body == made
    none = (await rig.api.get("/v1/suggestions?status=rejected", headers=ADMIN)).json()
    assert none["suggestions"] == []
    bad = await rig.api.get("/v1/suggestions?status=weird", headers=ADMIN)
    assert (bad.status_code, _code(bad)) == (400, "invalid_request")
    missing = await rig.api.get("/v1/suggestions/nope", headers=ADMIN)
    assert (missing.status_code, _code(missing)) == (404, "not_found")


async def test_reject_once(rig: Rig) -> None:
    made = (await rig.create()).json()
    url = f"/v1/suggestions/{made['id']}/reject"
    first = await rig.api.post(url, headers=ADMIN, json={"reviewer": "dana", "reason": "too wide"})
    assert first.status_code == 200
    assert (first.json()["status"], first.json()["decided_by"]) == ("rejected", "dana")
    assert first.json()["decision_reason"] == "too wide"
    again = await rig.api.post(url, headers=ADMIN, json={"reviewer": "eve", "reason": ""})
    assert again.status_code == 409


async def test_a_suggestion_goes_stale_when_the_active_version_moves(rig: Rig) -> None:
    made = (await rig.create()).json()
    body = {"policies": ACTIVE.replace("large refunds", "big refunds"), "author": "dana",
            "parent": rig.start}  # fmt: skip
    assert (await rig.api.post("/v1/policies", headers=ADMIN, json=body)).status_code == 200
    shown = (await rig.api.get(f"/v1/suggestions/{made['id']}", headers=ADMIN)).json()
    assert shown["stale"] is True


async def test_every_route_needs_the_admin_token(rig: Rig) -> None:
    made = (await rig.create()).json()
    sid = made["id"]
    calls = [
        rig.api.post("/v1/suggestions", json=rig.body()),
        rig.api.get("/v1/suggestions"),
        rig.api.get(f"/v1/suggestions/{sid}"),
        rig.api.post(f"/v1/suggestions/{sid}/reject", json={"reviewer": "a"}),
    ]
    for call in calls:
        assert (await call).status_code == 401


async def test_hostile_bodies_are_400_never_422(rig: Rig) -> None:
    for over in (
        {"template": "other"},
        {"scope": "x"},
        {"feedback_ids": "x"},
        {"gates": {}},
        {"author": ""},
        {"extra": 1},
    ):
        resp = await rig.create(**over)
        assert resp.status_code == 400, over
