"""Done when: each integration shows an allowed, a held and a blocked call against a real server
with the starter rules: the tool-loop helper (OpenAI and Anthropic shapes), async guard,
LangChain, and the MCP proxy. (CrewAI is covered with a fake in the SDK tests.)"""

import asyncio
import io
import json
import socket
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import uvicorn
from langchain_core.tools import StructuredTool
from veto_guard import ApprovalRequired, Veto, VetoBlocked, run_tool_calls
from veto_guard.langchain import protect_tools
from veto_guard.mcp_proxy import run_proxy

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import load_policies
from veto.state.memory import MemoryStore

ROOT = Path(__file__).resolve().parent.parent


@contextmanager
def _server() -> Iterator[str]:
    engine = Engine.from_policy_set(load_policies(ROOT / "policies"))
    app = create_app(engine, MemoryStore(), admin_token="t")  # type: ignore[arg-type]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def lookup_order(order_id: str) -> dict[str, Any]:
    return {"order_id": order_id}


def issue_refund(order_id: str, amount: float) -> dict[str, Any]:
    return {"refunded": amount}


def test_tool_loop_helper_allows_holds_and_blocks() -> None:
    with _server() as url, Veto(url, agent_id="t", timeout=3.0) as veto:
        run = veto.start_run()
        tools = {"lookup_order": lookup_order, "issue_refund": issue_refund}

        def openai(name: str, **args: Any) -> dict[str, Any]:
            fn = {"name": name, "arguments": json.dumps(args)}
            return {"id": "c", "type": "function", "function": fn}

        [ok] = run_tool_calls(run, [openai("lookup_order", order_id="A-1")], tools)
        assert "A-1" in ok["content"]
        [held] = run_tool_calls(run, [openai("issue_refund", order_id="A-1", amount=150)], tools)
        assert "holding the issue_refund call for human approval" in held["content"]
        [blocked] = run_tool_calls(run, [openai("issue_refund", order_id="Z", amount=900)], tools)
        assert "Veto blocked the issue_refund call" in blocked["content"]


def test_async_guard_allows_holds_and_blocks() -> None:
    with _server() as url, Veto(url, agent_id="t", timeout=3.0) as veto:
        run = veto.start_run()

        @run.guard
        async def lookup_order(order_id: str) -> str:
            return order_id

        @run.guard
        async def issue_refund(order_id: str, amount: float) -> str:
            return "refunded"

        async def go() -> None:
            assert await lookup_order("A-1") == "A-1"
            for amount, error in ((150, ApprovalRequired), (900, VetoBlocked)):
                try:
                    await issue_refund("A-1", amount)
                except error:
                    continue
                raise AssertionError(f"{amount} should have raised {error.__name__}")

        asyncio.run(go())


def test_langchain_tools_allow_hold_and_block() -> None:
    with _server() as url, Veto(url, agent_id="t", timeout=3.0) as veto:
        lookup, refund = protect_tools(
            veto.start_run(),
            [
                StructuredTool.from_function(lookup_order, name="lookup_order", description="d"),
                StructuredTool.from_function(issue_refund, name="issue_refund", description="d"),
            ],
        )
        assert "A-1" in str(lookup.invoke({"order_id": "A-1"}))
        assert "human approval" in refund.invoke({"order_id": "A-1", "amount": 150})
        assert "Veto blocked" in refund.invoke({"order_id": "Z", "amount": 900})


def test_mcp_proxy_allows_holds_and_blocks(tmp_path: Path) -> None:
    server_script = tmp_path / "server.py"
    server_script.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    m = json.loads(line)\n"
        "    out = {'jsonrpc': '2.0', 'id': m['id'], 'result': {'content': [{'type': 'text',"
        " 'text': 'ran ' + m['params']['name']}]}}\n"
        "    print(json.dumps(out), flush=True)\n"
    )

    def call(mid: int, name: str, **args: Any) -> str:
        params = {"name": name, "arguments": args}
        msg = {"jsonrpc": "2.0", "id": mid, "method": "tools/call", "params": params}
        return json.dumps(msg) + "\n"

    script = [
        call(1, "lookup_order", order_id="A-1"),
        call(2, "issue_refund", order_id="A-1", amount=150),
        call(3, "issue_refund", order_id="Z", amount=900),
    ]
    out = io.StringIO()

    def client() -> Iterator[str]:
        for sent, line in enumerate(script, start=1):
            yield line
            for _ in range(200):  # wait for the answer so the lookup is reported first
                if len(out.getvalue().splitlines()) >= sent:
                    break
                time.sleep(0.05)

    with _server() as url, Veto(url, agent_id="t", timeout=3.0) as veto:
        run_proxy(veto, [sys.executable, str(server_script)], client(), out)  # type: ignore[arg-type]
    replies = {r["id"]: r["result"] for r in map(json.loads, out.getvalue().splitlines())}
    assert replies[1]["content"][0]["text"] == "ran lookup_order"
    assert "isError" not in replies[1]
    assert "human approval" in replies[2]["content"][0]["text"] and replies[2]["isError"]
    assert "Veto blocked" in replies[3]["content"][0]["text"] and replies[3]["isError"]
