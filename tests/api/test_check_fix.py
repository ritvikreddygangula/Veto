"""/v1/check and the admin receipt show a rule's fix, and only where there is one."""

from typing import Any

import httpx

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import parse_policies
from veto.state.memory import MemoryStore

RULES = """version: 1
policies:
  - id: needs-lookup
    tools: [issue_refund]
    effect: block
    violation: "true"
    message: Look first.
    fix: {tool: lookup_order, hint: Look up this order first.}
  - id: plain
    tools: [issue_refund]
    effect: block
    violation: "true"
    message: Plain.
"""
ADMIN = {"Authorization": "Bearer admin"}


def _client() -> Any:
    app = create_app(
        Engine.from_policy_set(parse_policies(RULES)), MemoryStore(), admin_token="admin"
    )  # type: ignore[arg-type]
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_check_shows_fix_only_where_a_rule_has_one() -> None:
    async with _client() as c:
        body = {"run_id": "r", "tool": "issue_refund", "args": {"amount": 5}}
        resp = (await c.post("/v1/check", json=body)).json()
        by_id = {v["policy_id"]: v for v in resp["violations"]}
        assert by_id["needs-lookup"]["fix"] == {
            "tool": "lookup_order",
            "hint": "Look up this order first.",
        }
        assert set(by_id["plain"]) == {"policy_id", "effect", "message", "error"}


async def test_the_receipt_and_the_calls_list_show_it() -> None:
    async with _client() as c:
        body = {"run_id": "r", "tool": "issue_refund", "args": {"amount": 5}}
        call_id = (await c.post("/v1/check", json=body)).json()["call_id"]
        receipt = (await c.get(f"/v1/admin/calls/{call_id}", headers=ADMIN)).json()
        fixes = {v["policy_id"]: v.get("fix") for v in receipt["violations"]}
        assert fixes == {
            "needs-lookup": {"tool": "lookup_order", "hint": "Look up this order first."},
            "plain": None,
        }
        listed = (await c.get("/v1/admin/calls", headers=ADMIN)).json()["calls"][0]
        assert any(v.get("fix") for v in listed["violations"])
