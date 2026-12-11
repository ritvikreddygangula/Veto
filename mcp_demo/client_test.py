"""Veto guarding tools over real MCP: a ClientSession on stdio, a real server, a real Veto.

Each test opens its own MCP session, which is its own server process and its own Veto run.
Side effects are read from the shop's ledger file, outside the server process, so "the tool
never ran" is observed rather than trusted.
"""

from __future__ import annotations

import json
import re
import signal
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[1]
SERVER = REPO / "mcp_demo" / "server.py"


def _start_veto() -> tuple[subprocess.Popen[bytes], str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    cmd = [sys.executable, "-m", "veto.cli", "serve", "--addr", f"127.0.0.1:{port}"]
    proc = subprocess.Popen(
        [*cmd, "--store", "memory", "--policies", str(REPO / "policies")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 15
    while True:
        try:
            httpx.get(f"{url}/healthz", timeout=0.5)
            return proc, url
        except httpx.TransportError:
            if proc.poll() is not None or time.monotonic() > deadline:
                proc.kill()
                raise RuntimeError("veto serve did not start") from None
            time.sleep(0.1)


def _stop(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@pytest.fixture(scope="module")
def veto_url() -> Iterator[str]:
    proc, url = _start_veto()
    try:
        yield url
    finally:
        _stop(proc)


@dataclass
class Shop:
    """One MCP session, plus what it did as seen from outside the server process."""

    mcp: ClientSession
    veto_url: str
    log: Path
    ledger: Path
    outcome: str | None = None  # what the last result's _meta says happened
    meta: dict[str, Any] = field(default_factory=dict)  # the last result's whole _meta

    async def call(self, tool: str, **args: Any) -> tuple[bool, str]:
        """(is_error, text) of one real tools/call."""
        result = await self.mcp.call_tool(tool, args)
        self.meta = dict(result.meta or {})
        self.outcome = self.meta.get("veto-guard/outcome")
        return bool(result.is_error), "\n".join(c.text for c in result.content if c.type == "text")

    @property
    def effects(self) -> list[dict[str, Any]]:
        if not self.ledger.exists():
            return []
        return [json.loads(line) for line in self.ledger.read_text().splitlines()]

    @property
    def run_id(self) -> str:
        found = re.findall(r"veto run (\S+)", self.log.read_text())
        assert len(found) == 1, self.log.read_text()
        return str(found[0])

    def calls(self) -> list[dict[str, Any]]:
        resp = httpx.get(f"{self.veto_url}/v1/runs/{self.run_id}")
        assert resp.status_code == 200
        calls: list[dict[str, Any]] = resp.json()["calls"]
        return calls

    def decisions(self) -> list[tuple[str, str, str]]:
        return [(c["tool"], c["decision"], c["status"]) for c in self.calls()]


@asynccontextmanager
async def shop_session(veto_url: str, tmp: Path, name: str = "s") -> AsyncIterator[Shop]:
    log, ledger = tmp / f"{name}.log", tmp / f"{name}.ledger"
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER)],
        env={"VETO_URL": veto_url, "MCP_DEMO_LEDGER": str(ledger)},
        cwd=str(tmp),  # a desktop client starts the server from anywhere
    )
    with log.open("w") as errlog:
        async with (
            stdio_client(params, errlog=errlog) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            yield Shop(session, veto_url, log, ledger)


LOOKUP_OK = ("lookup_order", "allow", "succeeded")


async def test_tools_list_shows_real_schemas(veto_url: str, tmp_path: Path) -> None:
    async with shop_session(veto_url, tmp_path) as shop:
        tools = {t.name: t for t in (await shop.mcp.list_tools()).tools}
    assert set(tools) == {"lookup_order", "issue_refund", "send_email"}
    schema = tools["issue_refund"].input_schema
    assert schema["required"] == ["order_id", "amount"]
    assert schema["properties"]["amount"]["type"] == "number"
    assert all(t.description for t in tools.values())


async def test_happy_path(veto_url: str, tmp_path: Path) -> None:
    async with shop_session(veto_url, tmp_path) as shop:
        error, text = await shop.call("lookup_order", order_id="A-1001")
        assert not error and json.loads(text)["total"] == 42.5
        assert not (await shop.call("issue_refund", order_id="A-1001", amount=42.5))[0]
        assert not (
            await shop.call("send_email", to="jane@example.com", subject="Refund", body="Done")
        )[0]
        assert shop.decisions() == [
            LOOKUP_OK,
            ("issue_refund", "allow", "succeeded"),
            ("send_email", "allow", "succeeded"),
        ]
        assert [e["effect"] for e in shop.effects] == ["refund", "email"]


# (calls before the fault, the fault, decision, policy) for each fault in spec section 16.
LOOKUP = ("lookup_order", {"order_id": "A-1001"})
FAULTS: list[Any] = [
    pytest.param(
        [],
        ("issue_refund", {"order_id": "A-1001", "amount": 10.0}),
        "block",
        "refund-requires-order-lookup",
        id="refund_without_lookup",
    ),
    pytest.param(
        [LOOKUP],
        ("issue_refund", {"order_id": "B-2002", "amount": 10.0}),
        "block",
        "refund-requires-order-lookup",
        id="refund_wrong_order",
    ),
    pytest.param(
        [LOOKUP],
        ("issue_refund", {"order_id": "A-1001", "amount": 900.0}),
        "block",
        "refund-amount-cap",
        id="refund_over_cap",
    ),
    pytest.param(
        [LOOKUP],
        ("issue_refund", {"order_id": "A-1001", "amount": 250.0}),
        "require_approval",
        "refund-large-needs-approval",
        id="refund_needs_approval",
    ),
    pytest.param(
        [LOOKUP],
        ("send_email", {"to": "x@evil.example.net", "subject": "s", "body": "b"}),
        "block",
        "email-recipient-allowlist",
        id="email_external",
    ),
    pytest.param([LOOKUP, LOOKUP], LOOKUP, "block", "repeat-call-loop", id="repeat_loop"),
]


@pytest.mark.parametrize(("before", "fault", "decision", "policy"), FAULTS)
async def test_fault_is_refused_with_its_reason_and_no_side_effect(
    veto_url: str,
    tmp_path: Path,
    before: list[tuple[str, dict[str, Any]]],
    fault: tuple[str, dict[str, Any]],
    decision: str,
    policy: str,
) -> None:
    async with shop_session(veto_url, tmp_path) as shop:
        for tool, args in before:
            assert not (await shop.call(tool, **args))[0]
        error, text = await shop.call(fault[0], **fault[1])

        assert error
        last = shop.calls()[-1]
        assert (last["tool"], last["args"], last["decision"]) == (*fault, decision)
        assert policy in [v["policy_id"] for v in last["violations"]]
        # The model must be told what stopped, that it did not run, and why, or it cannot
        # give its user a straight answer.
        said = "blocked" if decision == "block" else "approval required"
        opening = (
            f"Veto blocked the {fault[0]} call, so it did not run."
            if decision == "block"
            else f"Veto is holding the {fault[0]} call for human approval, so it has not run."
        )
        assert text.startswith(opening)
        assert "Do not say it happened" in text
        assert shop.outcome == said
        assert all(v["message"].rstrip(".") in text for v in last["violations"])
        # Ids stay out of the text and go to programs in _meta.
        assert last["call_id"] not in text
        assert shop.meta["veto-guard/call_id"] == last["call_id"]
        assert policy in shop.meta["veto-guard/policies"]
        assert shop.effects == []

        # The same session keeps working after a refusal.
        assert not (await shop.call("lookup_order", order_id="B-2002"))[0]


async def test_failed_lookup_does_not_unlock_a_refund(veto_url: str, tmp_path: Path) -> None:
    async with shop_session(veto_url, tmp_path) as shop:
        error, text = await shop.call("lookup_order", order_id="Z-0000")
        assert error and "no order Z-0000" in text
        assert shop.outcome is None  # the tool's own failure, not Veto's
        error, text = await shop.call("issue_refund", order_id="Z-0000", amount=5.0)
        assert error and "refund-requires-order-lookup" in shop.meta["veto-guard/policies"]
        assert shop.decisions() == [
            ("lookup_order", "allow", "failed"),
            ("issue_refund", "block", "blocked"),
        ]
        assert shop.effects == []


async def test_veto_judges_the_values_that_run(veto_url: str, tmp_path: Path) -> None:
    async with shop_session(veto_url, tmp_path) as shop:
        await shop.call("lookup_order", order_id="A-1001")
        # The MCP layer turns "900" into 900.0 before the guard, so a string cannot slip by.
        error, _text = await shop.call("issue_refund", order_id="A-1001", amount="900")
        assert error and "refund-amount-cap" in shop.meta["veto-guard/policies"]
        assert shop.calls()[-1]["args"] == {"order_id": "A-1001", "amount": 900.0}
        assert not (await shop.call("issue_refund", order_id="A-1001", amount="12.5"))[0]
        assert shop.calls()[-1]["args"]["amount"] == 12.5
        assert [e["amount"] for e in shop.effects] == [12.5]


async def test_bad_calls_are_errors_that_never_reach_the_tool(
    veto_url: str, tmp_path: Path
) -> None:
    async with shop_session(veto_url, tmp_path) as shop:
        assert not (await shop.call("lookup_order", order_id="A-1001"))[0]
        error, text = await shop.call("issue_refund", order_id="A-1001")
        assert error and "amount" in text
        assert (await shop.call("issue_refund", order_id="A-1001", amount="lots"))[0]
        assert (await shop.call("drop_tables"))[0]
        # An argument the schema does not have is refused, not silently dropped: the model
        # would otherwise believe the bcc was sent.
        error, text = await shop.call(
            "send_email", to="a@example.com", subject="s", body="b", bcc="x@evil.example.net"
        )
        assert error and "bcc" in text
        assert shop.decisions() == [LOOKUP_OK]
        assert shop.effects == []
        assert not (await shop.call("issue_refund", order_id="A-1001", amount=5))[0]


async def test_two_sessions_are_two_runs(veto_url: str, tmp_path: Path) -> None:
    async with shop_session(veto_url, tmp_path, "a") as a:
        assert not (await a.call("lookup_order", order_id="A-1001"))[0]
        async with shop_session(veto_url, tmp_path, "b") as b:
            error, _text = await b.call("issue_refund", order_id="A-1001", amount=5.0)
            assert error and "refund-requires-order-lookup" in b.meta["veto-guard/policies"]
            assert a.run_id != b.run_id
        assert not (await a.call("issue_refund", order_id="A-1001", amount=5.0))[0]


async def test_veto_going_down_fails_closed_and_keeps_the_session(tmp_path: Path) -> None:
    proc, url = _start_veto()
    try:
        async with shop_session(url, tmp_path) as shop:
            assert not (await shop.call("lookup_order", order_id="A-1001"))[0]
            _stop(proc)
            for _ in range(2):  # the second call proves the session outlived the first error
                error, text = await shop.call("issue_refund", order_id="A-1001", amount=5.0)
                assert error and "cannot reach Veto" in text
                assert shop.outcome == "unavailable"
            assert shop.effects == []
            assert len((await shop.mcp.list_tools()).tools) == 3
    finally:
        _stop(proc)


def test_stdout_carries_only_the_protocol(veto_url: str, tmp_path: Path) -> None:
    # The official client skips junk lines, so this one reads the raw stream.
    hello = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "raw", "version": "0"},
        },
    }
    proc = subprocess.Popen(
        [sys.executable, str(SERVER)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={"VETO_URL": veto_url},
        cwd=tmp_path,
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps(hello) + "\n")
        proc.stdin.flush()
        first = proc.stdout.readline()
        rest, err = proc.communicate(timeout=10)  # closing stdin ends the server
    finally:
        proc.kill()
    lines = [first, *rest.splitlines()]
    assert [json.loads(line)["jsonrpc"] for line in lines] == ["2.0"] * len(lines)
    assert proc.returncode == 0 and "veto run " in err
