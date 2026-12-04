"""The demo support agent (sim/demo_agent.py) with its tools reached over MCP.

    uv run python -m mcp_demo.agent [--record PATH | --replay PATH] [--max-turns N]

It starts mcp_demo/server.py over stdio, asks it for its tools with `tools/list`, offers those
to the model, and runs each call the model makes as a real `tools/call`. It defines no tools of
its own. The prompts, the loop, the cassettes, the LLM_* settings and the exit codes are
sim/demo_agent.py's; see there. VETO_URL and MCP_DEMO_LEDGER are passed on to the server, which
inherits nothing else but a few basics such as PATH, and so never sees LLM_API_KEY.

How it knows that Veto is down: over MCP that is an ordinary tool error, with nothing but its
wording to tell it from a block. So the agent asks Veto instead of reading the wording. It
checks /healthz before it starts anything. It then reads its own run from Veto before each tool
call, and again after a tool error. If Veto cannot answer, the agent stops with exit code 1. If
it can, the newly recorded decision says whether the error was a block or something else.

Exit codes: 0 done, 1 Veto, the model or the MCP server could not be reached, 2 bad usage or
cassette.
"""

from __future__ import annotations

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

from sim import demo_agent

SERVER = Path(__file__).resolve().with_name("server.py")
MCP_TIMEOUT = 30.0
OUTCOMES = {"block": "blocked", "require_approval": "approval required"}


def check_health(veto: httpx.Client) -> None:
    try:
        resp = veto.get("/healthz")
    except httpx.HTTPError as exc:
        raise VetoUnavailable(str(exc)) from exc
    if resp.status_code != 200:
        raise VetoUnavailable(f"/healthz answered {resp.status_code}")


def recorded_calls(veto: httpx.Client, run_id: str) -> list[dict[str, Any]]:
    """The calls Veto has judged in this run so far. A run exists from its first call on."""
    try:
        resp = veto.get(f"/v1/runs/{run_id}")
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        calls: list[dict[str, Any]] = resp.json()["calls"]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise VetoUnavailable(str(exc)) from exc
    return calls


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


def remote_tool(
    portal: BlockingPortal, session: ClientSession, veto: httpx.Client, run_id: str, name: str
) -> Callable[..., Any]:
    """A function for demo_agent's loop that runs one MCP tool."""

    def call(**arguments: Any) -> Any:
        before = len(recorded_calls(veto, run_id))
        try:
            result = portal.call(session.call_tool, name, arguments)
        except MCPError as exc:  # a tool's own failure is a result, so this is the connection
            raise demo_agent.ToolsUnavailable(f"the MCP server failed: {exc}") from exc
        text = "\n".join(c.text for c in result.content if c.type == "text")
        if not result.is_error:
            return text if result.structured_content is None else result.structured_content
        new = recorded_calls(veto, run_id)[before:]
        if new and new[-1]["decision"] == "allow" and new[-1]["status"] != "failed":
            # Veto allowed the call but the server never heard back, so the tool did not run.
            raise VetoUnavailable(text)
        outcome = OUTCOMES.get(new[-1]["decision"], "error") if new else "error"
        raise demo_agent.ToolRefused(outcome, text)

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
    with httpx.Client(base_url=veto_url, timeout=5.0) as veto:
        try:
            check_health(veto)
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
                    {t.name: remote_tool(portal, session, veto, run_id, t.name) for t in tools},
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
