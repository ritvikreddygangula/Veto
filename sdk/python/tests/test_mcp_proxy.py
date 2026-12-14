"""veto-mcp-proxy: every tools/call is checked before the real MCP server sees it."""

from __future__ import annotations

import io
import json
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fakes import FakeServer, raise_, respond, violation

from veto_guard import Veto
from veto_guard.errors import VetoUnavailable
from veto_guard.mcp_proxy import run_proxy

MakeVeto = Callable[..., Veto]

CHILD = textwrap.dedent(
    """
    import json, sys
    log = open(sys.argv[1], "a")
    for line in sys.stdin:
        log.write(line); log.flush()
        msg = json.loads(line)
        method, mid = msg.get("method"), msg.get("id")
        if method == "exit":
            sys.exit(3)
        if mid is None:
            continue
        if method == "tools/call":
            name = msg["params"]["name"]
            if name == "boom":
                out = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": "x"}}
            elif name == "soft_fail":
                out = {"jsonrpc": "2.0", "id": mid,
                       "result": {"isError": True, "content": [{"type": "text", "text": "no"}]}}
            else:
                out = {"jsonrpc": "2.0", "id": mid,
                       "result": {"content": [{"type": "text", "text": "ran " + name}]}}
        else:
            out = {"jsonrpc": "2.0", "id": mid, "result": {"echo": method}}
        print(json.dumps(out), flush=True)
    """
)


def call(name: str, mid: Any = 1, **args: Any) -> dict[str, Any]:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "method": "tools/call"}
    msg["params"] = {"name": name, "arguments": args}
    if mid is not None:
        msg["id"] = mid
    return msg


class Result:
    def __init__(self, out: list[dict[str, Any]], seen: list[dict[str, Any]], code: int) -> None:
        self.out, self.seen, self.code = out, seen, code


@pytest.fixture
def proxy(tmp_path: Path, make_veto: MakeVeto) -> Callable[..., Result]:
    script, log = tmp_path / "child.py", tmp_path / "log.txt"
    script.write_text(CHILD)

    def go(lines: list[Any], veto: Veto | None = None) -> Result:
        text = "".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lines)
        stdout = io.StringIO()
        code = run_proxy(
            veto or make_veto(), [sys.executable, str(script), str(log)], io.StringIO(text), stdout
        )
        out = [json.loads(line) for line in stdout.getvalue().splitlines()]
        seen = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return Result(out, seen, code)

    return go


def test_other_messages_pass_through_unchanged(proxy: Callable[..., Result]) -> None:
    r = proxy([{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}])
    assert r.out == [{"jsonrpc": "2.0", "id": 1, "result": {"echo": "initialize"}}]
    assert r.seen[0]["method"] == "initialize"


def test_allowed_call_is_forwarded_and_its_outcome_reported(
    proxy: Callable[..., Result], server: FakeServer
) -> None:
    r = proxy([call("lookup_order", order_id="A-1")])
    assert r.out[0]["result"]["content"][0]["text"] == "ran lookup_order"
    assert server.check_bodies[0]["tool"] == "lookup_order"
    assert server.check_bodies[0]["args"] == {"order_id": "A-1"}
    assert server.bodies("/v1/calls/call_1/result")[0]["status"] == "succeeded"


def test_blocked_call_answers_with_the_model_text_and_never_reaches_the_server(
    proxy: Callable[..., Result], server: FakeServer
) -> None:
    server.checks = [respond("block", violations=[violation(message="Refund too large")])]
    r = proxy([call("issue_refund", mid=7, amount=900)])
    [reply] = r.out
    assert reply["id"] == 7 and reply["result"]["isError"] is True
    assert "Veto blocked the issue_refund call" in reply["result"]["content"][0]["text"]
    assert "Refund too large" in reply["result"]["content"][0]["text"]
    assert r.seen == []


def test_held_call_answers_that_a_person_must_approve(
    proxy: Callable[..., Result], server: FakeServer
) -> None:
    server.checks = [respond("require_approval", violations=[violation(message="needs a person")])]
    r = proxy([call("issue_refund", amount=150)])
    assert (
        "holding the issue_refund call for human approval"
        in r.out[0]["result"]["content"][0]["text"]
    )
    assert r.seen == []


@pytest.mark.parametrize("tool", ["boom", "soft_fail"])
def test_a_failing_tool_is_reported_failed(
    proxy: Callable[..., Result], server: FakeServer, tool: str
) -> None:
    proxy([call(tool)])
    assert server.bodies("/v1/calls/call_1/result")[0]["status"] == "failed"


def test_batches_are_rejected_and_never_forwarded(proxy: Callable[..., Result]) -> None:
    r = proxy(
        [[call("issue_refund", mid=1, amount=900), {"jsonrpc": "2.0", "id": 2, "method": "x"}]]
    )
    assert r.out[0]["error"]["code"] == -32600 and r.out[0]["id"] is None
    assert r.seen == []


@pytest.mark.parametrize(
    "line",
    [
        "not json at all",
        '{"jsonrpc":"2.0","id":1,"method":"tools/list","method":"tools/call"}',
        '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":NaN}}',
    ],
)
def test_unparsable_or_ambiguous_lines_are_refused_not_forwarded(
    proxy: Callable[..., Result], line: str
) -> None:
    r = proxy([line])
    assert r.out[0]["error"]["code"] in (-32700, -32600)
    assert r.seen == []


@pytest.mark.parametrize(
    "params",
    [None, {}, {"name": 5}, {"name": "x", "arguments": [1]}, {"name": "x", "arguments": "s"}],
)
def test_invalid_tools_call_params_are_refused(
    proxy: Callable[..., Result], server: FakeServer, params: Any
) -> None:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "id": 4, "method": "tools/call"}
    if params is not None:
        msg["params"] = params
    r = proxy([msg])
    assert r.out[0]["error"]["code"] == -32602 and r.out[0]["id"] == 4
    assert r.seen == [] and server.check_bodies == []


def test_a_notification_that_is_blocked_is_dropped_and_one_that_is_allowed_goes_through(
    proxy: Callable[..., Result], server: FakeServer
) -> None:
    server.checks = [respond("block", violations=[violation()]), respond("allow")]
    r = proxy([call("issue_refund", mid=None, amount=900), call("lookup_order", mid=None)])
    assert r.out == []
    assert [m["params"]["name"] for m in r.seen] == ["lookup_order"]
    assert len(server.check_bodies) == 2


def test_numeric_and_string_ids_are_different_calls(
    proxy: Callable[..., Result], server: FakeServer
) -> None:
    server.checks = [respond("allow", call_id="call_a"), respond("allow", call_id="call_b")]
    r = proxy([call("lookup_order", mid=1), call("lookup_order", mid="1")])
    assert sorted(type(m["id"]).__name__ for m in r.out) == ["int", "str"]
    assert server.bodies("/v1/calls/call_a/result")[0]["status"] == "succeeded"
    assert server.bodies("/v1/calls/call_b/result")[0]["status"] == "succeeded"


def test_veto_down_refuses_the_call_when_closed(
    proxy: Callable[..., Result], server: FakeServer
) -> None:
    server.checks = [raise_(VetoUnavailable("down"))]
    r = proxy([call("issue_refund", amount=5)])
    assert r.out[0]["result"]["isError"] is True
    assert "could not be reached" in r.out[0]["result"]["content"][0]["text"]
    assert r.seen == []


def test_veto_down_runs_the_call_when_open(
    proxy: Callable[..., Result], server: FakeServer, make_veto: MakeVeto
) -> None:
    server.checks = [raise_(VetoUnavailable("down"))]
    r = proxy([call("lookup_order")], veto=make_veto(fail_mode="open"))
    assert r.out[0]["result"]["content"][0]["text"] == "ran lookup_order"


def test_a_tool_name_veto_rejects_is_refused_with_a_message(
    proxy: Callable[..., Result], server: FakeServer
) -> None:
    body = {"error": {"code": "invalid_request", "message": "tool: bad name"}}
    server.checks = [httpx.Response(400, json=body)]
    r = proxy([call("has space")])
    assert r.out[0]["result"]["isError"] is True
    assert "refused to check" in r.out[0]["result"]["content"][0]["text"]
    assert r.seen == []


def test_the_proxy_exits_with_the_childs_exit_code(proxy: Callable[..., Result]) -> None:
    r = proxy([{"jsonrpc": "2.0", "method": "exit"}])
    assert r.code == 3


def test_client_eof_ends_the_session_cleanly(proxy: Callable[..., Result]) -> None:
    assert proxy([]).code == 0
