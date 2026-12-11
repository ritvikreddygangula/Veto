"""The demo support agent (sim/demo_agent.py) with its tools reached over MCP.

    uv run python -m mcp_demo.agent [--record PATH | --replay PATH] [--max-turns N]

It starts mcp_demo/server.py over stdio, asks it for its tools with `tools/list`, offers those
to the model, and runs each call the model makes as a real `tools/call`. It defines no tools of
its own. The prompts, the loop, the cassettes, the LLM_* settings and the exit codes are
sim/demo_agent.py's; see there. VETO_URL and MCP_DEMO_LEDGER are passed on to the server, which
inherits nothing else but a few basics such as PATH, and so never sees LLM_API_KEY.

How it knows that Veto is down: it checks /healthz before it starts anything, and after that
the server says so. A refused call carries its outcome in the result's `_meta`, so the agent
never reads the wording. An outage stops the agent with exit code 1; a block goes to the model.

Exit codes: 0 done, 1 Veto, the model or the MCP server could not be reached, 2 bad usage or
cassette.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from anyio.from_thread import BlockingPortal, start_blocking_portal
from mcp import ClientSession, MCPError, StdioServerParameters, stdio_client
from mcp.types import PaginatedRequestParams, Tool
from veto_guard import VetoUnavailable

from mcp_demo.server import OUTCOME_KEY, POLICIES_KEY
from sim import demo_agent

SERVER = Path(__file__).resolve().with_name("server.py")
MCP_TIMEOUT = 30.0


def check_health(veto_url: str) -> None:
    try:
        resp = httpx.get(f"{veto_url.rstrip('/')}/healthz", timeout=5.0)
    except httpx.HTTPError as exc:
        raise VetoUnavailable(str(exc)) from exc
    if resp.status_code != 200:
        raise VetoUnavailable(f"/healthz answered {resp.status_code}")


@asynccontextmanager
async def mcp_session(
    veto_url: str, run_id: str
) -> AsyncIterator[tuple[ClientSession, list[Tool]]]:
    env = {"VETO_URL": veto_url, "VETO_RUN_ID": run_id}
    if ledger := os.environ.get("MCP_DEMO_LEDGER"):
        env["MCP_DEMO_LEDGER"] = ledger
    params = StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env)
    async with (
        stdio_client(params, errlog=sys.stderr) as (read, write),
        ClientSession(read, write, read_timeout_seconds=MCP_TIMEOUT) as session,
    ):
        await session.initialize()
        page = await session.list_tools()
        tools = list(page.tools)
        while page.next_cursor is not None:
            page = await session.list_tools(params=PaginatedRequestParams(cursor=page.next_cursor))
            tools += page.tools
        yield session, tools


def openai_schema(tool: Tool) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description or "",
            "parameters": tool.input_schema,
        },
    }


def remote_tool(portal: BlockingPortal, session: ClientSession, name: str) -> Callable[..., Any]:
    """A function for demo_agent's loop that runs one MCP tool."""

    def call(**arguments: Any) -> Any:
        try:
            json.dumps(arguments, ensure_ascii=False).encode("utf-8")
        except ValueError as exc:  # a lone surrogate would break the connection itself
            raise demo_agent.ToolRefused("error", f"error: arguments: {exc}") from exc
        try:
            result = portal.call(session.call_tool, name, arguments)
        except MCPError as exc:  # a tool's own failure is a result, so this is the connection
            raise demo_agent.ToolsUnavailable(f"the MCP server failed: {exc}") from exc
        text = "\n".join(c.text for c in result.content if c.type == "text")
        if not result.is_error:
            return text if result.structured_content is None else result.structured_content
        meta = result.meta or {}
        outcome = meta.get(OUTCOME_KEY, "error")
        if outcome == "unavailable":
            raise VetoUnavailable(text)
        policies = meta.get(POLICIES_KEY)
        ids = tuple(str(p) for p in policies) if isinstance(policies, list) else ()
        raise demo_agent.ToolRefused(outcome, text, ids)

    return call


def main(
    argv: list[str] | None = None, *, model_transport: httpx.BaseTransport | None = None
) -> int:
    args = demo_agent.parse_args(argv)
    veto_url = os.environ.get("VETO_URL") or demo_agent.DEFAULT_VETO_URL
    run_id = uuid.uuid4().hex
    try:
        model = demo_agent.build_model(args, model_transport)
    except demo_agent.CassetteError as exc:
        print(f"mcp_agent: {exc}", file=sys.stderr)
        return 2
    except demo_agent.ModelError as exc:
        print(f"mcp_agent: {exc}", file=sys.stderr)
        return 1
    code = 1
    try:
        check_health(veto_url)
    except VetoUnavailable as exc:
        print(f"mcp_agent: cannot reach Veto at {veto_url} ({exc})", file=sys.stderr)
        model.close()
        return 1
    try:
        with (
            start_blocking_portal() as portal,
            portal.wrap_async_context_manager(mcp_session(veto_url, run_id)) as connected,
        ):
            session, tools = connected
            code = demo_agent.run_to_exit_code(
                "mcp_agent",
                veto_url,
                model,
                [openai_schema(t) for t in tools],
                {t.name: remote_tool(portal, session, t.name) for t in tools},
                args.max_turns,
            )
    except* (MCPError, OSError) as group:  # the SDK's task groups wrap what they raise
        reason: BaseException = group
        while isinstance(reason, BaseExceptionGroup):
            reason = reason.exceptions[0]
        print(f"mcp_agent: cannot use the MCP server: {reason}", file=sys.stderr)
        code = 1
    finally:
        model.close()
    print(f"veto run {run_id}", flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
