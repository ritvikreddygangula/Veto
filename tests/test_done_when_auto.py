"""Done when (roadmap 8): a suggestion inside the limits activates by itself, one outside them
waits for a person, and a forced spike in errors rolls it back (D-051 to D-054)."""

import asyncio
import os
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from test_done_when_suggestions import (  # type: ignore[import-not-found]
    ADMIN,
    BOUNDARY,
    HELD,
    VERIFIED,
    _active_set,
    _boundary,
    _refund,
)

from veto.api.app import create_app
from veto.engine import Engine
from veto.learn.gates import gate_suggestion
from veto.learn.propose import Proposal, propose
from veto.policy import PolicySet, dump_policies, load_policies
from veto.replay.traces import load_traces
from veto.state.base import Store, utc_now
from veto.state.memory import MemoryStore

URL = os.environ.get("VETO_TEST_DATABASE_URL")
TOOL = "issue_refund"
LIMITS = {
    "equals": {"category": ["damaged"]},
    "ceilings": {"amount": 300},
    "min_feedback": 3,
    "min_checks": 10,
    "min_shadow_minutes": 60,
    "watch_minutes": 120,
    "min_watch_calls": 20,
}


class Clock:
    def __init__(self) -> None:
        self.now = utc_now()

    def __call__(self) -> Any:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += timedelta(**kw)


class Hook:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    async def __call__(self, rec: Any) -> None:
        return None

    async def event(self, message: dict[str, Any]) -> None:
        self.events.append(message)


@pytest.fixture(params=["memory", "postgres"])
async def rig(
    request: pytest.FixtureRequest,
) -> AsyncIterator[tuple[httpx.AsyncClient, Store, Clock, Hook]]:
    clock, hook = Clock(), Hook()
    store: Store
    if request.param == "memory":
        store = MemoryStore(clock=clock)
    else:
        if not URL:
            pytest.skip("VETO_TEST_DATABASE_URL not set")
        import psycopg

        from veto.state.postgres import PostgresStore

        store = PostgresStore(URL, clock=clock)
        await store.open()
        async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
            await conn.execute(
                "TRUNCATE calls, runs, feedback, policy_activations,"
                " shadow_candidates, suggestions,"
                " auto_settings, auto_activations, policy_versions"
            )
    engine = Engine.from_policy_set(load_policies("policies"))
    app = create_app(
        engine, store, admin_token="adm", context_token="ctx", policy_poll_seconds=0,
        clock=clock, notifier=hook,
    )  # fmt: skip
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            yield c, store, clock, hook


async def _approve(
    api: httpx.AsyncClient, tag: str, amounts: tuple[int, ...], category: str, ceiling: int
) -> None:
    for i, amount in enumerate(amounts):
        (decision,) = await _refund(api, f"{tag}-{i}", amount, category, VERIFIED)
        assert decision == "require_approval"
    pending = (await api.get("/v1/approvals", headers=ADMIN)).json()["approvals"]
    mine = [p for p in pending if p["run_id"].startswith(f"{tag}-")]
    assert len(mine) == len(amounts)
    for p in mine:
        resp = await api.post(
            f"/v1/calls/{p['call_id']}/approve",
            headers=ADMIN,
            json={
                "reviewer": "dana",
                "reason": f"{category}, verified",
                "scope": "category",
                "conditions": {
                    "arg_max": {"amount": ceiling},
                    "arg_equals": {"category": category},
                },
            },
        )
        assert resp.status_code == 200, resp.text


async def _post(
    api: httpx.AsyncClient, proposal: Proposal, active: PolicySet, rows: list[Any]
) -> str:
    traces = load_traces("testdata/traces")
    gates = await asyncio.to_thread(gate_suggestion, proposal, active, traces, rows)
    assert gates.passed, [c for c in gates.checks if not c.passed]
    body = {
        "template": proposal.template, "tool": proposal.tool, "rule_id": proposal.rule_id,
        "base_version": active.version, "content": dump_policies(proposal.candidate.policies),
        "scope": proposal.scope.to_json(), "reason": proposal.reason,
        "feedback_ids": proposal.feedback_ids, "gates": gates.to_json(), "author": "veto-cli",
    }  # fmt: skip
    made = await api.post("/v1/suggestions", headers=ADMIN, json=body)
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


async def _spike(api: httpx.AsyncClient, tag: str, n: int, failed: int) -> None:
    """n verified damaged refunds of 250 (allowed by the new rules); `failed` report a failure."""
    for i in range(n):
        run = f"{tag}-{i}"
        order = {"order_id": f"o-{run}"}
        looked = await api.post(
            "/v1/check", json={"run_id": run, "tool": "lookup_order", "args": order}
        )
        await api.post(f"/v1/calls/{looked.json()['call_id']}/result", json={"status": "succeeded"})
        body = {
            "run_id": run, "tool": TOOL, "context": VERIFIED,
            "args": {**order, "amount": 250, "category": "damaged"},
        }  # fmt: skip
        got = await api.post("/v1/check", json=body, headers={"X-Veto-Context-Token": "ctx"})
        assert got.json()["decision"] == "allow"
        status = "failed" if i < failed else "succeeded"
        reported = await api.post(
            f"/v1/calls/{got.json()['call_id']}/result", json={"status": status}
        )
        assert reported.status_code == 204


async def _run(api: httpx.AsyncClient, **body: Any) -> list[dict[str, Any]]:
    resp = await api.post("/v1/auto/run", headers=ADMIN, json=body)
    assert resp.status_code == 200, resp.text
    out: list[dict[str, Any]] = resp.json()["outcomes"]
    return out


async def test_inside_the_limits_it_activates_outside_it_waits_and_errors_roll_it_back(
    rig: tuple[httpx.AsyncClient, Store, Clock, Hook],
) -> None:
    api, store, clock, hook = rig
    before = await _boundary(api, "before")
    seed = (await store.get_active_policy()).version  # type: ignore[union-attr]
    assert before["250 verified damaged"] == ["require_approval"]

    # the damaged group stays inside the limits; the defective one asks for up to 400, above 300
    await _approve(api, "wide", (300, 350, 400), "defective", 400)
    await _approve(api, "held", (150, 200, 250), "damaged", 250)
    rows = (await api.get("/v1/feedback", headers=ADMIN, params={"limit": 500})).json()["feedback"]
    active = await _active_set(api)
    proposals = {
        o.scope.equals["category"]: o for o in propose(rows, active) if isinstance(o, Proposal)
    }
    assert set(proposals) == {"damaged", "defective"}
    assert all(p.rule_id == HELD for p in proposals.values())

    # the tool is in suggest mode first, so suggestions are accepted; the wide one comes first
    put = lambda mode, **kw: api.put(  # noqa: E731
        f"/v1/auto/{TOOL}", headers=ADMIN, json={"mode": mode, "actor": "dana", **kw}
    )
    assert (await put("suggest")).status_code == 200
    wide = await _post(api, proposals["defective"], active, rows)
    inside = await _post(api, proposals["damaged"], active, rows)
    assert (await put("bounded", limits=LIMITS)).status_code == 200

    # (b) outside the limits: it waits, and a dry run says which limit it exceeds
    dry = await _run(api, dry_run=True)
    outside = [o for o in dry if o["ref"] == wide]
    assert outside[0]["kind"] == "outside_limits" and "amount" in outside[0]["detail"]
    assert "400" in outside[0]["detail"] and "300" in outside[0]["detail"]

    # (a) inside the limits: the shadow run starts, traffic arrives, time passes, it activates
    first = await _run(api)
    assert [o["kind"] for o in first if o["ref"] == inside] == ["waiting"]
    assert (await api.get("/v1/shadow", headers=ADMIN)).json()["candidate"] is not None
    for i in range(8):
        await _refund(api, f"in-{i}", 120 + i * 15, context=VERIFIED)
    for i in range(4):
        await _refund(api, f"out-{i}", 200, category="late", context=VERIFIED)
    await _boundary(api, "shadow")
    early = await _run(api)
    assert [o["kind"] for o in early if o["ref"] == inside] == ["waiting"]  # under 60 minutes
    assert (await api.get("/v1/policies")).json()["version"] == seed
    clock.advance(hours=2)
    done = await _run(api)
    assert [o["kind"] for o in done if o["ref"] == inside] == ["activated"]
    live = (await api.get("/v1/policies")).json()["version"]
    assert live != seed
    assert (await api.get(f"/v1/suggestions/{inside}", headers=ADMIN)).json()[
        "decided_by"
    ] == "auto"
    assert (await api.get(f"/v1/suggestions/{wide}", headers=ADMIN)).json()["status"] == "proposed"
    acts = (await api.get("/v1/auto/activations", headers=ADMIN)).json()["activations"]
    assert len(acts) == 1 and acts[0]["status"] == "watching" and acts[0]["previous"] == seed
    assert (
        acts[0]["authority"]["kind"] == "auto"
        and acts[0]["authority"]["limits"]["min_checks"] == 10
    )
    assert acts[0]["evidence"]["feedback"] == 3 and acts[0]["evidence"]["shadow"]["unexpected"] == 0
    assert [e["event"] for e in hook.events] == ["auto_activated"]

    after = await _boundary(api, "after")
    assert after["250 verified damaged"] == ["allow"]
    for name in BOUNDARY:
        if name != "250 verified damaged":
            assert after[name] == before[name], name

    # (c) a forced spike in errors: the next pass rolls it back and says so
    clock.advance(minutes=10)
    await _spike(api, "spike", 25, failed=10)
    out = await _run(api)
    rolled = [o for o in out if o["kind"] == "rolled_back"]
    assert len(rolled) == 1 and "error rate" in rolled[0]["detail"]
    assert (await api.get("/v1/policies")).json()["version"] == seed
    assert (await store.get_active_policy()).version == seed  # type: ignore[union-attr]
    back = await _boundary(api, "back")
    assert back == before  # the old behavior is back, boundary by boundary
    setting = (await api.get(f"/v1/auto/{TOOL}", headers=ADMIN)).json()
    assert setting["mode"] == "suggest" and setting["updated_by"] == "auto"
    acts = (await api.get("/v1/auto/activations", headers=ADMIN)).json()["activations"]
    assert acts[0]["status"] == "rolled_back" and acts[0]["outcome"]["error_rate"] == 0.4
    assert [e["event"] for e in hook.events] == ["auto_activated", "auto_rolled_back"]
    assert "error rate" in hook.events[1]["reason"] and "args" not in hook.events[1]
    assert await _run(api) == []  # automation is off for this tool until a person looks
