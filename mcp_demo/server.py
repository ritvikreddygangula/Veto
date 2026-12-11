"""An MCP server whose three tools are guarded by Veto (stdio transport).

    uv run python mcp_demo/server.py

A stdio server is one process per client session, so one process is one Veto run: what the
model did earlier in the session decides what it may do next. The run id is logged to stderr,
because stdout belongs to the protocol.

Environment:
    VETO_URL          default http://127.0.0.1:8080
    VETO_RUN_ID       use this run id instead of a fresh one
    MCP_DEMO_LEDGER   append every real side effect (refund, email) to this file as JSON lines

The orders are fake and in memory. No email is sent and no money moves.
"""

from __future__ import annotations

import functools
import json
import os
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from veto_guard import ApprovalRequired, Run, Veto, VetoBlocked, VetoError, VetoUnavailable

DEFAULT_VETO_URL = "http://127.0.0.1:8080"
OUTCOME_KEY = "veto-guard/outcome"  # blocked, approval required, unavailable or error
CALL_ID_KEY = "veto-guard/call_id"  # on blocked and approval required only
POLICIES_KEY = "veto-guard/policies"  # the ids of the policies that stopped the call


class Shop:
    """A fake order store. Side effects go to the ledger, so they can be seen from outside."""

    def __init__(self, ledger: Path | None = None) -> None:
        self.orders: dict[str, dict[str, Any]] = {
            "A-1001": {"order_id": "A-1001", "customer": "jane@example.com", "total": 42.5},
            "B-2002": {"order_id": "B-2002", "customer": "omar@example.com", "total": 310.0},
        }
        self._ledger = ledger
        self._lock = threading.Lock()  # the MCP SDK runs sync tools on worker threads

    def record(self, effect: str, **details: Any) -> None:
        if self._ledger is None:
            return
        with self._lock, self._ledger.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"effect": effect, **details}) + "\n")


def explain_refusals[**P, R](fn: Callable[P, R]) -> Callable[P, R | CallToolResult]:
    """Turn Veto's exceptions into tool errors the model can read.

    The SDK treats any exception it does not know as a crash and sends only "Error executing
    tool <name>". A model that is not told why it was blocked cannot recover, so this matters
    as much as the guard itself. The text is for the model. `_meta` says the same thing for
    programs, so a client can tell a block from an outage without reading the wording.
    """

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R | CallToolResult:
        try:
            return fn(*args, **kwargs)
        except VetoBlocked as exc:
            return _refusal("blocked", exc)
        except ApprovalRequired as exc:
            return _refusal("approval required", exc)
        except VetoUnavailable as exc:
            return _refusal("unavailable", exc)
        except VetoError as exc:  # Veto refused the request itself
            return _refusal("error", exc)

    return wrapper


def _refusal(outcome: str, exc: VetoError) -> CallToolResult:
    meta: dict[str, Any] = {OUTCOME_KEY: outcome}
    if isinstance(exc, VetoBlocked | ApprovalRequired):
        # The model gets a plain account it can pass on to its user. The ids are for programs.
        text = exc.for_model()
        meta[CALL_ID_KEY] = exc.call_id
        meta[POLICIES_KEY] = [v.policy_id for v in exc.violations]
    else:
        text = str(exc)
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True, _meta=meta)


class StrictServer(MCPServer):
    """Refuses arguments a tool does not have.

    The SDK drops them silently. A model that adds `bcc` would be told the email went out as
    asked, and Veto would never see the field.
    """

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        for tool in await self.list_tools():
            if tool.name == name:
                unknown = sorted(set(arguments) - set(tool.input_schema.get("properties", {})))
                if unknown:
                    raise ToolError(f"{name} has no argument named {', '.join(unknown)}")
        return await super().call_tool(name, arguments, context)


def build_server(run: Run, shop: Shop) -> MCPServer:
    server = StrictServer(
        "veto-demo-shop",
        instructions="Support tools for a small shop. Look up an order before refunding it.",
        log_level="WARNING",
    )

    @server.tool()
    @explain_refusals
    @run.guard
    def lookup_order(order_id: str) -> dict[str, Any]:
        """Fetch an order by its id, for example A-1001."""
        if order_id not in shop.orders:
            raise ToolError(f"no order {order_id}")
        return shop.orders[order_id]

    @server.tool()
    @explain_refusals
    @run.guard
    def issue_refund(order_id: str, amount: float) -> dict[str, Any]:
        """Refund part or all of an order."""
        shop.record("refund", order_id=order_id, amount=amount)
        return {"refund_id": f"R-{order_id}", "order_id": order_id, "amount": amount}

    @server.tool()
    @explain_refusals
    @run.guard
    def send_email(to: str, subject: str, body: str) -> dict[str, Any]:
        """Email one customer."""
        shop.record("email", to=to, subject=subject)
        return {"sent": True, "to": to}

    return server


def main() -> int:
    ledger = os.environ.get("MCP_DEMO_LEDGER")
    run_id = os.environ.get("VETO_RUN_ID")
    with Veto(
        os.environ.get("VETO_URL") or DEFAULT_VETO_URL, agent_id="mcp-demo", timeout=2.0
    ) as veto:
        run = veto.run(run_id) if run_id else veto.start_run()
        print(f"veto run {run.run_id}", file=sys.stderr, flush=True)
        build_server(run, Shop(Path(ledger) if ledger else None)).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
