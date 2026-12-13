"""The done-when line of trusted facts, on both stores: a rule on `context.claim.verified`
holds the call when the agent puts `verified: true` in its own args, and allows it when the
backend supplies it."""

import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.cli import main
from veto.engine import Engine
from veto.policy import parse_policies
from veto.state.base import Store
from veto.state.memory import MemoryStore

URL = os.environ.get("VETO_TEST_DATABASE_URL")
ADMIN = {"Authorization": "Bearer adm"}
BACKEND = {"X-Veto-Context-Token": "ctx"}
RULES = """\
version: 1
policies:
  - id: refund-needs-verified-claim
    description: a large refund is held unless the backend verified the claim
    tools: [issue_refund]
    effect: require_approval
    violation: "call.args.amount > 100 && !(has(context.claim) && context.claim.verified == true)"
    message: the claim is not verified
"""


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
                "TRUNCATE calls, runs, feedback, policy_activations, "
                "shadow_candidates, suggestions,"
                " auto_settings, auto_activations, policy_versions"
            )
    engine = Engine.from_policy_set(parse_policies(RULES, "rules.yaml"))
    app = create_app(engine, store, admin_token="adm", context_token="ctx", policy_poll_seconds=0)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            yield c, store


def _refund(run: str, **extra: Any) -> dict[str, Any]:
    return {"run_id": run, "tool": "issue_refund", "args": {"amount": 500}, **extra}


async def test_the_agent_cannot_fake_a_fact_but_the_backend_can_supply_it(
    served: tuple[httpx.AsyncClient, Store],
) -> None:
    api, store = served
    # (a) the agent puts verified: true in its own args
    lying = _refund("a", args={"amount": 500, "verified": True, "claim": {"verified": True}})
    assert (await api.post("/v1/check", json=lying)).json()["decision"] == "require_approval"
    # (b) the agent sends its own context without the token: refused, nothing stored
    sneaky = await api.post("/v1/check", json=_refund("b", context={"claim": {"verified": True}}))
    assert sneaky.status_code == 400 and sneaky.json()["error"]["code"] == "untrusted_context"
    assert (await api.get("/v1/runs/b")).status_code == 404
    # (c) the backend supplies the verified claim
    ctx = {"claim": {"verified": True, "category": "damaged"}}
    ok = await api.post("/v1/check", json=_refund("c", context=ctx), headers=BACKEND)
    assert ok.json()["decision"] == "allow"
    # (d) the backend says it is not verified
    no = await api.post(
        "/v1/check", json=_refund("d", context={"claim": {"verified": False}}), headers=BACKEND
    )
    assert no.json()["decision"] == "require_approval"
    # (e) the stored call and the admin view carry the facts; the agent endpoints do not
    assert (await store.get_call(ok.json()["call_id"])).context == ctx
    (held,) = [
        a
        for a in (await api.get("/v1/approvals", headers=ADMIN)).json()["approvals"]
        if a["run_id"] == "d"
    ]
    assert held["context"] == {"claim": {"verified": False}}
    assert "damaged" not in (await api.get("/v1/runs/c")).text


def test_a_replay_trace_with_context_passes_veto_test(tmp_path: Path) -> None:
    (tmp_path / "policies").mkdir()
    (tmp_path / "policies" / "rules.yaml").write_text(RULES)
    rows = [
        {
            "run_id": "a",
            "step": 1,
            "tool": "issue_refund",
            "args": {"amount": 500, "verified": True},
            "expect": "require_approval",
            "expect_policies": ["refund-needs-verified-claim"],
        },
        {
            "run_id": "b",
            "step": 1,
            "tool": "issue_refund",
            "args": {"amount": 500},
            "context": {"claim": {"verified": True}},
            "expect": "allow",
        },
        {
            "run_id": "c",
            "step": 1,
            "tool": "issue_refund",
            "args": {"amount": 500},
            "context": {"claim": {"verified": False}},
            "expect": "require_approval",
        },
    ]
    (tmp_path / "t.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    code = main(
        ["test", "--policies", str(tmp_path / "policies"), "--traces", str(tmp_path / "t.jsonl")]
    )
    assert code == 0
