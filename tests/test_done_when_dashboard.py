"""Done when: a held call shows up for a reviewer with the user's earlier calls, and the
dashboard is served with a strict CSP."""

import httpx

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import load_policies
from veto.state.memory import MemoryStore

TOKEN = "t-admin"
CTX = {"X-Veto-Context-Token": "t-ctx"}
AUTH = {"Authorization": f"Bearer {TOKEN}"}


async def test_held_call_carries_user_history_and_ui_is_served() -> None:
    engine = Engine.from_policy_set(load_policies("policies"))
    app = create_app(
        engine,
        MemoryStore(),
        admin_token=TOKEN,
        context_token="t-ctx",  # type: ignore[arg-type]
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        for run, amount in (("r1", 150), ("r2", 220)):
            look = (
                await c.post(
                    "/v1/check",
                    json={"run_id": run, "tool": "lookup_order", "args": {"order_id": "A-1"}},
                )
            ).json()
            await c.post(
                f"/v1/calls/{look['call_id']}/result", json={"status": "succeeded", "result": {}}
            )
            body = {
                "run_id": run,
                "tool": "issue_refund",
                "args": {"order_id": "A-1", "amount": amount},
                "context": {"user_id": "cust_maya"},
            }
            held = (await c.post("/v1/check", json=body, headers=CTX)).json()
            assert held["decision"] == "require_approval"
        items = (await c.get("/v1/approvals", headers=AUTH)).json()["approvals"]
        newest = items[0]
        assert newest["user_history"]["nth"] == 2
        page = await c.get("/ui")
        assert page.status_code == 200
        assert "default-src 'self'" in page.headers["content-security-policy"]
