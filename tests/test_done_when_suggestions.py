"""The done-when line of rule suggestions, on both stores: three approved damaged-item refunds
become one narrowed rule, gated, shadowed on real traffic and accepted, and every boundary case
around it still decides as before."""

import asyncio
import os
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.learn.gates import gate_suggestion
from veto.learn.propose import Proposal, propose
from veto.policy import PolicySet, dump_policies, load_policies, parse_policies
from veto.replay.traces import load_traces
from veto.state.base import AutoSetting, Store, utc_now
from veto.state.memory import MemoryStore

URL = os.environ.get("VETO_TEST_DATABASE_URL")
ADMIN = {"Authorization": "Bearer adm"}
BACKEND = {"X-Veto-Context-Token": "ctx"}
VERIFIED = {"claim": {"verified": True}}
HELD = "refund-large-needs-approval"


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
        await store.open()  # migrates; the tables must exist before they are truncated
        async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
            await conn.execute(
                "TRUNCATE calls, runs, feedback, policy_activations,"
                " shadow_candidates, suggestions,"
                " auto_settings, auto_activations, policy_versions"
            )
    engine = Engine.from_policy_set(load_policies("policies"))
    app = create_app(engine, store, admin_token="adm", context_token="ctx", policy_poll_seconds=0)
    async with app.router.lifespan_context(app):
        # no setting means manual (D-051): this test is about suggestions, so say so
        await store.set_auto_setting(AutoSetting("issue_refund", "suggest", {}, "test", utc_now()))
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            yield c, store


async def _refund(
    api: httpx.AsyncClient,
    run: str,
    amount: float,
    category: str = "damaged",
    context: dict[str, Any] | None = None,
    times: int = 1,
) -> list[str]:
    """A lookup of the order, then the refund `times` times; the refunds' decisions."""
    order = {"order_id": f"o-{run}"}
    looked = await api.post(
        "/v1/check", json={"run_id": run, "tool": "lookup_order", "args": order}
    )
    await api.post(f"/v1/calls/{looked.json()['call_id']}/result", json={"status": "succeeded"})
    body: dict[str, Any] = {
        "run_id": run,
        "tool": "issue_refund",
        "args": {**order, "amount": amount, "category": category},
    }
    if context is not None:
        body["context"] = context
    out = []
    for _ in range(times):
        resp = await api.post("/v1/check", json=body, headers=BACKEND if context else {})
        assert resp.status_code == 200, resp.text
        out.append(str(resp.json()["decision"]))
    return out


# What the rules decide around the approved decisions. Each is a fresh run.
BOUNDARY: dict[str, dict[str, Any]] = {
    "250 verified damaged": {"amount": 250, "context": VERIFIED},
    "251 verified damaged": {"amount": 251, "context": VERIFIED},
    "zero": {"amount": 0, "context": VERIFIED},
    "minus one": {"amount": -1, "context": VERIFIED},
    "501": {"amount": 501, "context": VERIFIED},
    "another category": {"amount": 200, "category": "late", "context": VERIFIED},
    "no claim": {"amount": 200},
    "unverified claim": {"amount": 200, "context": {"claim": {"verified": False}}},
    "251 twice": {"amount": 251, "context": VERIFIED, "times": 2},
}


async def _boundary(api: httpx.AsyncClient, tag: str) -> dict[str, list[str]]:
    return {
        name: await _refund(api, f"{tag}-{i}", **kw)
        for i, (name, kw) in enumerate(BOUNDARY.items())
    }


async def _approve_three(api: httpx.AsyncClient) -> None:
    for i, amount in enumerate((150, 200, 250)):
        (decision,) = await _refund(api, f"held-{i}", amount, context=VERIFIED)
        assert decision == "require_approval"
    pending = (await api.get("/v1/approvals", headers=ADMIN)).json()["approvals"]
    refunds = [p for p in pending if p["run_id"].startswith("held-")]
    assert len(refunds) == 3
    for p in refunds:
        resp = await api.post(
            f"/v1/calls/{p['call_id']}/approve",
            headers=ADMIN,
            json={
                "reviewer": "dana",
                "reason": "damaged in transit, verified",
                "scope": "category",
                "conditions": {"arg_max": {"amount": 250}, "arg_equals": {"category": "damaged"}},
            },
        )
        assert resp.status_code == 200, resp.text


async def _active_set(api: httpx.AsyncClient) -> PolicySet:
    versions = (await api.get("/v1/policies/versions", headers=ADMIN)).json()
    live = versions["active"]
    content = (await api.get(f"/v1/policies/{live}", headers=ADMIN)).json()["content"]
    parsed = parse_policies(content, "active")
    return PolicySet(parsed.policies, live)


async def test_three_approvals_become_one_gated_accepted_rule(
    served: tuple[httpx.AsyncClient, Store],
) -> None:
    api, store = served
    before = await _boundary(api, "before")
    assert before["250 verified damaged"] == ["require_approval"]
    await _approve_three(api)

    # generate: the same library calls the CLI makes
    rows = (await api.get("/v1/feedback", headers=ADMIN, params={"limit": 500})).json()["feedback"]
    active = await _active_set(api)
    traces = load_traces("testdata/traces")
    outcomes = propose(rows, active)
    (proposal,) = [o for o in outcomes if isinstance(o, Proposal)]
    assert (proposal.template, proposal.rule_id, proposal.tool) == ("narrow", HELD, "issue_refund")
    gates = await asyncio.to_thread(gate_suggestion, proposal, active, traces, rows)
    assert gates.passed, [c for c in gates.checks if not c.passed]
    body = {
        "template": proposal.template,
        "tool": proposal.tool,
        "rule_id": proposal.rule_id,
        "base_version": active.version,
        "content": dump_policies(proposal.candidate.policies),
        "scope": proposal.scope.to_json(),
        "reason": proposal.reason,
        "feedback_ids": proposal.feedback_ids,
        "gates": gates.to_json(),
        "author": "veto-cli",
    }
    made = await api.post("/v1/suggestions", headers=ADMIN, json=body)
    assert made.status_code == 201, made.text
    sid = made.json()["id"]

    # show: the three decisions are what it rests on
    shown = (await api.get(f"/v1/suggestions/{sid}", headers=ADMIN)).json()
    assert len(shown["feedback_ids"]) == 3 and shown["stale"] is False
    assert [c["passed"] for c in shown["gates"]["checks"]] == [True] * 6
    assert shown["scope"]["equals"] == {"category": "damaged"}
    assert shown["scope"]["max"] == {"amount": 250.0}
    assert shown["scope"]["facts"] == {"claim.verified": True}

    # accept before any shadow traffic is refused and changes nothing
    refused = await api.post(
        f"/v1/suggestions/{sid}/accept", headers=ADMIN, json={"reviewer": "dana", "reason": "ok"}
    )
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "shadow_not_clean")
    assert (await store.get_active_policy()).version == active.version  # type: ignore[union-attr]

    # shadow, then 20 or more checks of mixed traffic
    shadowed = await api.post(
        f"/v1/suggestions/{sid}/shadow", headers=ADMIN, json={"actor": "dana"}
    )
    assert shadowed.status_code == 200
    for i in range(8):  # in scope: the candidate allows what the active rules hold
        await _refund(api, f"in-{i}", 120 + i * 15, context=VERIFIED)
    for i in range(4):  # out of scope: both agree
        await _refund(api, f"out-{i}", 200, category="late", context=VERIFIED)
    await _boundary(api, "shadow")
    mid = (await api.get(f"/v1/suggestions/{sid}", headers=ADMIN)).json()["shadow"]
    assert mid["checks"] >= 20 and mid["unexpected"] == 0 and mid["clean"] is True

    accepted = await api.post(
        f"/v1/suggestions/{sid}/accept", headers=ADMIN, json={"reviewer": "dana", "reason": "ok"}
    )
    assert accepted.status_code == 200, accepted.text
    new = accepted.json()["accepted_version"]
    assert (await store.get_active_policy()).version == new  # type: ignore[union-attr]
    assert (await api.get("/v1/policies")).json()["version"] == new

    # the damaged, verified refund of 250 goes through; every boundary case is as before
    after = await _boundary(api, "after")
    assert before["250 verified damaged"] == ["require_approval"]
    assert after["250 verified damaged"] == ["allow"]
    for name in BOUNDARY:
        if name != "250 verified damaged":
            assert after[name] == before[name], name
    assert after["251 verified damaged"] == ["require_approval"]
    assert after["zero"] == after["minus one"] == after["501"] == ["block"]
    assert after["another category"] == ["require_approval"]
    assert after["no claim"] == ["require_approval"]
    assert after["unverified claim"] == ["require_approval"]
    assert after["251 twice"] == ["require_approval", "require_approval"]
