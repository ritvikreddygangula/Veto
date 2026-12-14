"""veto-mcp-proxy: put Veto in front of any stdio MCP server.

    veto-mcp-proxy --url http://127.0.0.1:8080 -- npx some-mcp-server

The MCP client (Claude Desktop, Cursor, an agent framework) starts this instead of the real
server. Every `tools/call` is checked with Veto first. An allowed call is forwarded and its
outcome reported; a blocked or held one is answered here with an `isError` result the model
can read, and the real server never sees it. Everything else passes through untouched.

It fails closed. A line it cannot read as one JSON object (including batches, which MCP does
not allow, and objects with repeated keys, which two parsers can read differently) is refused,
not forwarded, so a call cannot slip past the check by being odd.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import subprocess
import sys
import threading
from collections.abc import Sequence
from typing import Any, TextIO

from veto_guard._json import shape_result
from veto_guard.client import Run, Veto
from veto_guard.errors import (
    ApprovalRequired,
    VetoBlocked,
    VetoRequestError,
    VetoUnavailable,
)

log = logging.getLogger("veto_guard.mcp_proxy")

PARSE_ERROR, INVALID_REQUEST, INVALID_PARAMS = -32700, -32600, -32602


class _Duplicate(ValueError):
    pass


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise _Duplicate(key)
        out[key] = value
    return out


def _refuse_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _id_key(value: Any) -> tuple[str, Any]:
    return (type(value).__name__, value)


class _Proxy:
    def __init__(self, veto: Veto, child: subprocess.Popen[str], client_out: TextIO) -> None:
        self.run: Run = veto.start_run()
        self.veto = veto
        self.child = child
        self.client_out = client_out
        self.out_lock = threading.Lock()
        self.pending: dict[tuple[str, Any], str] = {}  # request id -> Veto call id
        self.pending_lock = threading.Lock()

    # ---- writing ------------------------------------------------------------------------
    def to_client(self, message: dict[str, Any] | str) -> None:
        text = message if isinstance(message, str) else json.dumps(message)
        with self.out_lock:
            self.client_out.write(text.rstrip("\n") + "\n")
            self.client_out.flush()

    def to_child(self, line: str) -> None:
        assert self.child.stdin is not None
        try:
            self.child.stdin.write(line.rstrip("\n") + "\n")
            self.child.stdin.flush()
        except (BrokenPipeError, ValueError):
            pass  # the child is gone; the main loop will see its exit

    def error(self, mid: Any, code: int, message: str) -> None:
        self.to_client({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}})

    def refuse(self, mid: Any, text: str) -> None:
        """Answer a tools/call as a failed tool call the model can read."""
        if mid is None:
            return  # a notification has no one to answer
        result = {"content": [{"type": "text", "text": text}], "isError": True}
        self.to_client({"jsonrpc": "2.0", "id": mid, "result": result})

    # ---- client -> child ----------------------------------------------------------------
    def from_client(self, line: str) -> None:
        if not line.strip():
            return
        try:
            msg = json.loads(
                line, object_pairs_hook=_no_duplicate_keys, parse_constant=_refuse_constant
            )
        except _Duplicate:
            return self.error(None, INVALID_REQUEST, "repeated keys are not accepted")
        except ValueError:
            return self.error(None, PARSE_ERROR, "could not parse the message as JSON")
        if isinstance(msg, list):
            return self.error(None, INVALID_REQUEST, "batches are not supported")
        if not isinstance(msg, dict):
            return self.error(None, INVALID_REQUEST, "a message must be a JSON object")
        if msg.get("method") != "tools/call":
            return self.to_child(line)
        self.tools_call(msg, line)

    def tools_call(self, msg: dict[str, Any], line: str) -> None:
        mid = msg.get("id")
        params = msg.get("params")
        name = params.get("name") if isinstance(params, dict) else None
        args = params.get("arguments") if isinstance(params, dict) else None
        if args is None:
            args = {}
        if not isinstance(name, str) or not isinstance(args, dict):
            if mid is not None:
                self.error(
                    mid, INVALID_PARAMS, "tools/call needs a string name and object arguments"
                )
            return
        try:
            decision = self.run.check(name, args)
        except VetoUnavailable as exc:
            if self.veto.fail_mode == "open":
                log.warning(
                    "Veto unavailable, running %s unchecked (fail_mode=open): %s", name, exc
                )
                return self.to_child(line)
            return self.refuse(
                mid,
                f"Veto could not be reached, so {name} did not run. Tell the user it was not done.",
            )
        except VetoRequestError as exc:
            return self.refuse(mid, f"Veto refused to check {name} ({exc}), so it did not run.")
        if decision.observed:
            log.warning("%s would have been %s (observe mode)", name, decision.observed)
        if decision.decision == "block":
            return self.refuse(
                mid, VetoBlocked(decision.violations, decision.call_id, name).for_model()
            )
        if decision.decision == "require_approval":
            held = ApprovalRequired(decision.violations, decision.call_id, name)
            return self.refuse(mid, held.for_model())
        if mid is not None:
            with self.pending_lock:
                self.pending[_id_key(mid)] = decision.call_id
        self.to_child(line)

    # ---- child -> client ----------------------------------------------------------------
    def from_child(self, line: str) -> None:
        self.to_client(line)
        try:
            msg = json.loads(line)
        except ValueError:
            return
        if not isinstance(msg, dict) or "id" not in msg or "method" in msg:
            return
        with self.pending_lock:
            call_id = self.pending.pop(_id_key(msg["id"]), None)
        if call_id is None:
            return
        result = msg.get("result")
        failed = "error" in msg or (isinstance(result, dict) and result.get("isError") is True)
        try:
            if failed:
                code = (
                    msg["error"].get("code") if isinstance(msg.get("error"), dict) else "tool_error"
                )
                self.run.report(call_id, "failed", {"error": str(code)})
            else:
                self.run.report(call_id, "succeeded", shape_result(result))
        except Exception as exc:  # reporting must never break the session
            log.warning("could not report call %s: %s", call_id, exc)


def run_proxy(veto: Veto, command: Sequence[str], stdin: TextIO, stdout: TextIO) -> int:
    """Run `command` as the MCP server, checking every tools/call. Returns its exit code."""
    child = subprocess.Popen(
        list(command),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    proxy = _Proxy(veto, child, stdout)
    assert child.stdout is not None and child.stdin is not None

    def pump_child() -> None:
        assert child.stdout is not None
        for line in child.stdout:
            proxy.from_child(line)

    child_reader = threading.Thread(target=pump_child, daemon=True)
    child_reader.start()

    def pump_client() -> None:
        for line in stdin:
            proxy.from_client(line)
        with contextlib.suppress(BrokenPipeError, ValueError):
            child.stdin.close()  # type: ignore[union-attr]

    client_reader = threading.Thread(target=pump_client, daemon=True)
    client_reader.start()
    try:
        code = child.wait()
        child_reader.join(timeout=5)
    finally:
        if child.poll() is None:
            child.terminate()
    return code


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="veto-mcp-proxy",
        description="Check every MCP tools/call with Veto before the real server sees it.",
        usage="veto-mcp-proxy [--url URL] [--agent-id ID] [--fail-open] -- COMMAND [ARGS...]",
    )
    parser.add_argument("--url", default=os.environ.get("VETO_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--agent-id", default=os.environ.get("VETO_AGENT_ID", "mcp-proxy"))
    parser.add_argument(
        "--fail-open",
        action="store_true",
        help="run calls unchecked if Veto cannot be reached (default: refuse them)",
    )
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("give the MCP server command after --")
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)  # stdout is the protocol
    veto = Veto(
        args.url,
        agent_id=args.agent_id,
        timeout=2.0,
        fail_mode="open" if args.fail_open else "closed",
    )
    with veto:
        return run_proxy(veto, command, sys.stdin, sys.stdout)


if __name__ == "__main__":
    sys.exit(main())
