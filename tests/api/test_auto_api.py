"""The /v1/auto routes, the manual-mode gate and the background pass (D-051 to D-054)."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest
from test_suggestions_api import ACTIVE, PASSED, Rig  # type: ignore[import-not-found]

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import parse_policies
from veto.state import MemoryStore

ADMIN = {"Authorization": "Bearer adm"}
SCOPE = {"tool": "refund", "equals": {"category": "damaged"}, "max": {"amount": 300}, "facts": {}}
LIMITS = {
    "equals": {"category": ["damaged"]},
    "ceilings": {"amount": 300},
    "min_feedback": 3,
    "min_checks": 3,
    "min_shadow_minutes": 0,
}

Make = Callable[..., Awaitable[Rig]]


class Hook:
    """A notifier: the approval call and the automatic events."""

    def __init__(self, fail: bool = False) -> None:
        self.events: list[dict[str, Any]] = []
        self.fail = fail

    async def __call__(self, rec: Any) -> None:
        return None

    async def event(self, message: dict[str, Any]) -> None:
        if self.fail:
            raise RuntimeError("webhook down")
        self.events.append(message)


@pytest.fixture
async def make() -> AsyncIterator[Make]:
    stack: list[Any] = []

    async def build(**kw: Any) -> Rig:
        store = MemoryStore()
        engine = Engine.from_policy_set(parse_policies(ACTIVE, "a.yaml"))
        kw.setdefault("admin_token", "adm")
        app = create_app(engine, store, policy_poll_seconds=0, **kw)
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


def _code(resp: httpx.Response) -> str:
    return str(resp.json()["error"]["code"])


async def _put(rig: Rig, tool: str, **body: Any) -> httpx.Response:
    body.setdefault("actor", "dana")
    return await rig.api.put(f"/v1/auto/{tool}", headers=ADMIN, json=body)


async def _ready(rig: Rig) -> dict[str, Any]:
    """A bounded tool and one suggestion inside its limits; the shadow run has not started."""
    made = await rig.create(scope=SCOPE, feedback_ids=["a", "b", "c"], gates=PASSED)
    assert made.status_code == 201, made.text
    assert (await _put(rig, "refund", mode="bounded", limits=LIMITS)).status_code == 200
    out: dict[str, Any] = made.json()
    return out


async def _shadowed(rig: Rig, n: int = 3) -> None:
    for i in range(n):
        body = {"run_id": f"r{i}", "tool": "refund", "args": {"amount": 200, "category": "damaged"}}
        assert (await rig.api.post("/v1/check", json=body)).json()["decision"] == "require_approval"


async def _run(rig: Rig, **body: Any) -> list[dict[str, Any]]:
    resp = await rig.api.post("/v1/auto/run", headers=ADMIN, json=body)
    assert resp.status_code == 200, resp.text
    out: list[dict[str, Any]] = resp.json()["outcomes"]
    return out


async def test_modes_default_to_manual_and_can_be_set(make: Make) -> None:
    rig = await make()
    assert (await rig.api.get("/v1/auto", headers=ADMIN)).json() == {"tools": []}
    shown = (await rig.api.get("/v1/auto/refund", headers=ADMIN)).json()
    assert shown["mode"] == "manual" and shown["limits"] == {} and shown["updated_by"] is None
    put = await _put(rig, "refund", mode="bounded", limits={"ceilings": {"amount": 300}})
    assert put.status_code == 200
    out = put.json()
    assert (out["tool"], out["mode"], out["updated_by"]) == ("refund", "bounded", "dana")
    assert out["limits"]["ceilings"] == {"amount": 300} and out["limits"]["min_checks"] == 50
    assert out["updated_at"].endswith("Z")
    assert (await rig.api.get("/v1/auto", headers=ADMIN)).json()["tools"] == [out]
    assert (await rig.api.get("/v1/auto/refund", headers=ADMIN)).json() == out


async def test_bounded_needs_a_bound(make: Make) -> None:
    rig = await make()
    for limits in ({}, {"min_checks": 5}, {"equals": {}, "ceilings": {}}):
        resp = await _put(rig, "refund", mode="bounded", limits=limits)
        assert (resp.status_code, _code(resp)) == (400, "invalid_request")
    assert (await rig.api.get("/v1/auto", headers=ADMIN)).json() == {"tools": []}


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "bounded", "limits": {"nope": 1}},
        {"mode": "bounded", "limits": {"ceilings": {"amount": "lots"}}},
        {"mode": "suggest", "limits": "x"},
        {"mode": "auto", "limits": {}},
        {"mode": "suggest", "extra": 1},
        {"limits": {}},
    ],
)
async def test_bad_bodies_are_400_never_422(make: Make, body: dict[str, Any]) -> None:
    rig = await make()
    resp = await _put(rig, "refund", **body)
    assert (resp.status_code, _code(resp)) == (400, "invalid_request")


async def test_a_manual_tool_gets_no_suggestions(make: Make) -> None:
    rig = await make()
    resp = await rig.post({})
    assert (resp.status_code, _code(resp)) == (409, "mode_manual")
    assert "veto auto set" in resp.json()["error"]["message"]
    await _put(rig, "refund", mode="manual")
    assert _code(await rig.post({})) == "mode_manual"
    await _put(rig, "refund", mode="suggest")
    assert (await rig.post({})).status_code == 201


async def test_a_dry_run_changes_nothing_and_a_real_run_activates(make: Make) -> None:
    rig = await make(suggest_min_shadow=3)
    s = await _ready(rig)
    first = await _run(rig)
    assert [o["kind"] for o in first] == ["waiting"] and "started" in first[0]["detail"]
    assert (await rig.api.get("/v1/shadow", headers=ADMIN)).json()["candidate"] == (
        s["candidate_version"]
    )
    await _shadowed(rig)
    dry = await _run(rig, dry_run=True)
    assert dry[0]["detail"].startswith("would activate") and dry[0]["ref"] == s["id"]
    assert (await rig.api.get("/v1/policies")).json()["version"] == rig.start
    real = await _run(rig)
    assert [o["kind"] for o in real] == ["activated"]
    assert (await rig.api.get("/v1/policies")).json()["version"] == s["candidate_version"]
    shown = (await rig.api.get(f"/v1/suggestions/{s['id']}", headers=ADMIN)).json()
    assert (shown["status"], shown["decided_by"]) == ("accepted", "auto")


async def test_activations_list_and_filters(make: Make) -> None:
    rig = await make()
    s = await _ready(rig)
    await _run(rig)
    await _shadowed(rig)
    await _run(rig)
    body = (await rig.api.get("/v1/auto/activations", headers=ADMIN)).json()
    (act,) = body["activations"]
    assert (act["tool"], act["status"], act["version"]) == (
        "refund",
        "watching",
        s["candidate_version"],
    )
    assert act["previous"] == rig.start and act["suggestion_id"] == s["id"]
    assert act["authority"]["kind"] == "auto" and act["authority"]["limits"]["min_checks"] == 3
    assert act["evidence"]["feedback"] == 3 and act["diff"][0]["rule_id"] == "refund-held"
    assert act["activated_at"].endswith("Z") and act["closed_at"] is None
    for q, n in (
        ("tool=refund", 1),
        ("tool=ship", 0),
        ("status=watching", 1),
        ("status=confirmed", 0),
    ):
        got = (await rig.api.get(f"/v1/auto/activations?{q}", headers=ADMIN)).json()
        assert len(got["activations"]) == n, q
    assert (await rig.api.get("/v1/auto/activations?status=nope", headers=ADMIN)).status_code == 400


async def test_every_route_needs_the_admin_token(make: Make) -> None:
    rig = await make()
    calls = [
        ("GET", "/v1/auto"), ("GET", "/v1/auto/refund"), ("PUT", "/v1/auto/refund"),
        ("GET", "/v1/auto/activations"), ("POST", "/v1/auto/run"),
    ]  # fmt: skip
    for method, path in calls:
        resp = await rig.api.request(method, path, json={})
        assert (resp.status_code, _code(resp)) == (401, "unauthorized"), path
    bare = await make(admin_token=None)
    for method, path in calls:
        assert (await bare.api.request(method, path, json={})).status_code == 503, path


async def test_the_background_pass_activates_without_a_request(make: Make) -> None:
    rig = await make(auto_poll_seconds=0.05)
    s = await _ready(rig)
    for _ in range(100):  # the first pass loads the candidate into the shadow slot
        cand = (await rig.api.get("/v1/shadow", headers=ADMIN)).json()["candidate"]
        if cand == s["candidate_version"]:
            break
        await asyncio.sleep(0.02)
    assert cand == s["candidate_version"]
    await _shadowed(rig)
    for _ in range(100):
        if (await rig.api.get("/v1/policies")).json()["version"] == s["candidate_version"]:
            break
        await asyncio.sleep(0.02)
    assert (await rig.api.get("/v1/policies")).json()["version"] == s["candidate_version"]


async def test_a_webhook_event_is_sent_and_a_broken_one_does_not_stop_activation(
    make: Make,
) -> None:
    for fail in (False, True):
        hook = Hook(fail)
        rig = await make(notifier=hook)
        s = await _ready(rig)
        await _run(rig)
        await _shadowed(rig)
        assert [o["kind"] for o in await _run(rig)] == ["activated"]
        assert (await rig.api.get("/v1/policies")).json()["version"] == s["candidate_version"]
        assert [e["event"] for e in hook.events] == ([] if fail else ["auto_activated"])


async def test_a_failing_pass_never_breaks_a_check(
    make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = await make(auto_poll_seconds=0.02)

    async def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("db gone")

    monkeypatch.setattr(rig.store, "list_auto_settings", boom)
    out = await _run(rig)
    assert [o["kind"] for o in out] == ["error"] and "db gone" not in str(out)
    await asyncio.sleep(0.1)  # the loop has failed a few times by now
    body = {"run_id": "x", "tool": "refund", "args": {"amount": 5, "category": "damaged"}}
    assert (await rig.api.post("/v1/check", json=body)).json()["decision"] == "allow"


@pytest.mark.parametrize("tool", ["has space", "a" * 129, "x;y"])
async def test_a_tool_name_must_be_a_plain_id(make: Make, tool: str) -> None:
    rig = await make()
    resp = await _put(rig, tool, mode="suggest")
    assert (resp.status_code, _code(resp)) == (400, "invalid_request")
    assert (await rig.api.get("/v1/auto", headers=ADMIN)).json() == {"tools": []}
