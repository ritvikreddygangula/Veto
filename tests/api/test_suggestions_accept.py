"""Accepting a suggestion needs a clean shadow run and then publishes as the learner (D-050)."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest
from test_suggestions_api import ACTIVE, PASSED, SCOPE, Rig, _narrowed  # type: ignore[import-not-found]

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import parse_policies
from veto.state import MemoryStore, Suggestion

ADMIN = {"Authorization": "Bearer adm"}
BOUNDED = {"tool": "refund", "equals": {"category": "damaged"}, "max": {"amount": 300}, "facts": {}}

Make = Callable[[int], Awaitable[Rig]]


@pytest.fixture
async def make() -> AsyncIterator[Make]:
    stack: list[Any] = []

    async def build(min_shadow: int) -> Rig:
        store = MemoryStore()
        engine = Engine.from_policy_set(parse_policies(ACTIVE, "a.yaml"))
        app = create_app(
            engine,
            store,
            admin_token="adm",
            policy_poll_seconds=0,
            suggest_min_shadow=min_shadow,
        )
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        ctx = app.router.lifespan_context(app)
        await ctx.__aenter__()
        client = httpx.AsyncClient(transport=transport, base_url="http://t")
        stack.append((ctx, client))
        return Rig(client, store, engine.policy_version)

    yield build
    for ctx, client in stack:
        await client.aclose()
        await ctx.__aexit__(None, None, None)


async def _check(rig: Rig, run: str, amount: float, category: str, tool: str = "refund") -> str:
    body = {"run_id": run, "tool": tool, "args": {"amount": amount, "category": category}}
    resp = await rig.api.post("/v1/check", json=body)
    assert resp.status_code == 200
    return str(resp.json()["decision"])


async def _suggest(rig: Rig, **over: Any) -> dict[str, Any]:
    resp = await rig.create(**over)
    assert resp.status_code == 201, resp.text
    out: dict[str, Any] = resp.json()
    return out


async def _shadow(rig: Rig, sid: str) -> httpx.Response:
    return await rig.api.post(
        f"/v1/suggestions/{sid}/shadow", headers=ADMIN, json={"actor": "dana"}
    )


async def _accept(rig: Rig, sid: str) -> httpx.Response:
    return await rig.api.post(
        f"/v1/suggestions/{sid}/accept", headers=ADMIN, json={"reviewer": "dana", "reason": "ok"}
    )


def _code(resp: httpx.Response) -> str:
    return str(resp.json()["error"]["code"])


async def _active(rig: Rig) -> str:
    live = await rig.store.get_active_policy()
    assert live is not None
    return live.version


async def test_shadow_loads_the_candidate_without_changing_the_active_rules(make: Make) -> None:
    rig = await make(20)
    s = await _suggest(rig)
    before = len(await rig.store.list_activations())
    resp = await _shadow(rig, s["id"])
    assert resp.status_code == 200 and resp.json() == {"candidate": s["candidate_version"]}
    shown = (await rig.api.get("/v1/shadow", headers=ADMIN)).json()
    assert shown["candidate"] == s["candidate_version"]
    assert await _active(rig) == rig.start
    assert len(await rig.store.list_activations()) == before


async def test_accept_without_shadow_traffic_is_refused(make: Make) -> None:
    rig = await make(20)
    s = await _suggest(rig)
    resp = await _accept(rig, s["id"])
    assert (resp.status_code, _code(resp)) == (409, "shadow_not_clean")
    assert "0 checks" in resp.json()["error"]["message"]
    assert await _active(rig) == rig.start


async def test_a_zero_minimum_accepts_and_publishes_the_suggestions_rules(make: Make) -> None:
    rig = await make(0)
    s = await _suggest(rig)
    resp = await _accept(rig, s["id"])
    assert resp.status_code == 200, resp.text
    done = resp.json()
    assert (done["status"], done["decided_by"]) == ("accepted", "dana")
    assert done["accepted_version"] == s["candidate_version"]
    live = await rig.store.get_active_policy()
    assert live is not None and live.version == s["candidate_version"]
    assert "damaged" in live.content
    assert (await rig.api.get("/v1/policies")).json()["version"] == s["candidate_version"]
    last = (await rig.store.list_activations())[0]
    assert last.actor == "dana"


async def test_clean_in_scope_traffic_lets_accept_through(make: Make) -> None:
    rig = await make(3)
    s = await _suggest(rig)
    await _shadow(rig, s["id"])
    for n in range(3):
        assert await _check(rig, f"r{n}", 200, "damaged") == "require_approval"
    assert (await _accept(rig, s["id"])).status_code == 200
    assert await _check(rig, "after", 200, "damaged") == "allow"
    assert await _check(rig, "other", 200, "late") == "require_approval"


async def test_a_disagreement_outside_the_scope_blocks_accept(make: Make) -> None:
    rig = await make(2)
    s = await _suggest(rig, scope=BOUNDED)  # the rule exempts any amount; the scope stops at 300
    await _shadow(rig, s["id"])
    await _check(rig, "in", 200, "damaged")
    await _check(rig, "out", 500, "damaged")
    resp = await _accept(rig, s["id"])
    assert (resp.status_code, _code(resp)) == (409, "shadow_not_clean")
    assert "1 unexpected" in resp.json()["error"]["message"]
    assert await _active(rig) == rig.start


async def test_a_disagreement_in_the_wrong_direction_blocks_accept(make: Make) -> None:
    hold = ACTIVE + (
        "  - id: hold-gift\n    description: hold gifts\n    tools: [refund]\n"
        "    effect: block\n    violation: 'call.args.category == \"gift\"'\n    message: held\n"
    )
    rig = await make(1)
    s = await _suggest(
        rig,
        template="hold",
        rule_id="hold-gift",
        content=hold,
        scope={"tool": "refund", "equals": {"category": "gift"}, "max": {}, "facts": {}},
    )
    await _shadow(rig, s["id"])
    assert (
        await _check(rig, "g", 5, "gift") == "allow"
    )  # the candidate would block: not require_approval
    resp = await _accept(rig, s["id"])
    assert (resp.status_code, _code(resp)) == (409, "shadow_not_clean")


async def test_show_reports_the_shadow_state_the_way_accept_judges_it(make: Make) -> None:
    rig = await make(2)
    s = await _suggest(rig, scope=BOUNDED)
    await _shadow(rig, s["id"])
    await _check(rig, "in", 200, "damaged")
    first = (await rig.api.get(f"/v1/suggestions/{s['id']}", headers=ADMIN)).json()["shadow"]
    assert first == {
        "checks": 1,
        "disagreements": 1,
        "unexpected": 0,
        "truncated": False,
        "minimum": 2,
        "clean": False,
    }
    await _check(rig, "out", 500, "damaged")
    second = (await rig.api.get(f"/v1/suggestions/{s['id']}", headers=ADMIN)).json()["shadow"]
    assert (second["checks"], second["unexpected"], second["clean"]) == (2, 1, False)


async def test_show_says_clean_when_accept_would_pass(make: Make) -> None:
    rig = await make(1)
    s = await _suggest(rig)
    await _shadow(rig, s["id"])
    await _check(rig, "in", 200, "damaged")
    shown = (await rig.api.get(f"/v1/suggestions/{s['id']}", headers=ADMIN)).json()
    assert shown["shadow"]["clean"] is True


async def test_a_decided_suggestion_is_not_called_stale(make: Make) -> None:
    rig = await make(0)
    s = await _suggest(rig)
    done = (await _accept(rig, s["id"])).json()
    assert done["status"] == "accepted" and done["stale"] is False
    shown = (await rig.api.get(f"/v1/suggestions/{s['id']}", headers=ADMIN)).json()
    assert shown["stale"] is False  # its base is not active any more because it was accepted
    listed = (await rig.api.get("/v1/suggestions", headers=ADMIN)).json()["suggestions"]
    assert listed[0]["stale"] is False


async def test_accept_twice_publishes_once(make: Make) -> None:
    rig = await make(0)
    s = await _suggest(rig)
    assert (await _accept(rig, s["id"])).status_code == 200
    count = len(await rig.store.list_activations())
    again = await _accept(rig, s["id"])
    assert again.status_code == 409
    assert len(await rig.store.list_activations()) == count


async def test_accept_after_another_publish_is_stale_and_publishes_nothing(make: Make) -> None:
    rig = await make(0)
    s = await _suggest(rig)
    body = {"policies": ACTIVE.replace("large refunds", "big refunds"), "author": "eve",
            "parent": rig.start}  # fmt: skip
    assert (await rig.api.post("/v1/policies", headers=ADMIN, json=body)).status_code == 200
    count = len(await rig.store.list_activations())
    resp = await _accept(rig, s["id"])
    assert (resp.status_code, _code(resp)) == (409, "stale_suggestion")
    assert len(await rig.store.list_activations()) == count
    assert (await _shadow(rig, s["id"])).status_code == 409


async def test_a_rejected_suggestion_cannot_be_accepted(make: Make) -> None:
    rig = await make(0)
    s = await _suggest(rig)
    url = f"/v1/suggestions/{s['id']}/reject"
    await rig.api.post(url, headers=ADMIN, json={"reviewer": "dana"})
    assert (await _accept(rig, s["id"])).status_code == 409
    assert await _active(rig) == rig.start


async def test_a_suggestion_that_edits_a_locked_rule_is_refused_at_accept(make: Make) -> None:
    rig = await make(0)
    text = ACTIVE.replace("never wipe", "wipe is fine")
    added = await rig.store.add_suggestion(
        Suggestion(
            id="",
            status="proposed",
            template="narrow",
            tool="wipe",
            rule_id="no-wipe",
            base_version=rig.start,
            candidate_version=parse_policies(text).version,
            content=text,
            scope=SCOPE,
            reason="by hand",
            feedback_ids=[],
            gates=PASSED,
            author="eve",
            created_at=_now(),
        )
    )
    resp = await _accept(rig, added.id)
    assert resp.status_code == 400 and "locked" in resp.json()["error"]["message"]
    assert await _active(rig) == rig.start


async def test_two_concurrent_accepts_make_one_activation(make: Make) -> None:
    rig = await make(0)
    s = await _suggest(rig)
    before = len(await rig.store.list_activations())
    first, second = await asyncio.gather(_accept(rig, s["id"]), _accept(rig, s["id"]))
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    assert len(await rig.store.list_activations()) == before + 1


async def test_accept_and_shadow_need_the_admin_token(make: Make) -> None:
    rig = await make(0)
    s = await _suggest(rig)
    for path in ("shadow", "accept"):
        resp = await rig.api.post(f"/v1/suggestions/{s['id']}/{path}", json={})
        assert resp.status_code == 401


async def test_the_candidate_text_is_what_the_suggestion_carries(make: Make) -> None:
    rig = await make(0)
    s = await _suggest(rig)
    assert s["content"] == _narrowed()


def _now() -> Any:
    from veto.state import utc_now

    return utc_now()
