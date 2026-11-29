"""Command line entry point: veto serve | validate | test."""

from __future__ import annotations

import argparse
import ipaddress
import logging
import os
import sys
from typing import Any

import uvicorn

from veto.api.app import create_app
from veto.engine import Engine
from veto.logging import configure_logging
from veto.policy import PolicyError, load_policies
from veto.state.base import CallRecord, CheckInput, Decide, RunView, StoreError

log = logging.getLogger("veto")

DEFAULT_ADDR = "127.0.0.1:8080"
DEFAULT_POLICIES = "./policies"


def parse_addr(addr: str) -> tuple[str, int]:
    """Split "host:port" into (host, port). Raise ValueError naming the bad addr."""
    host, sep, port_text = addr.rpartition(":")
    if not sep or not host or not port_text.isdigit() or not 0 < int(port_text) < 65536:
        raise ValueError(f"addr must look like host:port, got {addr!r}")
    return host, int(port_text)


def is_loopback(host: str) -> bool:
    """True if host only accepts connections from this machine."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="veto", description="Policy checks for agent tool calls.")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the HTTP API")
    serve.add_argument("--addr", default=os.environ.get("VETO_ADDR") or DEFAULT_ADDR)

    validate = sub.add_parser("validate", help="validate policy files")
    validate.add_argument("--policies", default=os.environ.get("VETO_POLICIES") or DEFAULT_POLICIES)
    sub.add_parser("test", help="replay labeled traces against policies")
    return parser


class _PlaceholderStore:
    """Stand-in so `veto serve` starts. The next task replaces it with the memory store."""

    async def ping(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def check(self, inp: CheckInput, decide: Decide) -> tuple[CallRecord, bool]:
        raise StoreError("store not configured")

    async def report_result(self, call_id: str, status: str, result: dict[str, Any]) -> None:
        raise StoreError("store not configured")

    async def get_run(self, run_id: str) -> RunView:
        raise StoreError("store not configured")


def _serve(addr: str) -> int:
    try:
        host, port = parse_addr(addr)
    except ValueError as exc:
        print(f"veto: {exc}", file=sys.stderr)
        return 2
    configure_logging()
    policies = os.environ.get("VETO_POLICIES") or DEFAULT_POLICIES
    try:
        engine = Engine.from_policy_set(load_policies(policies))
    except PolicyError as exc:
        print(f"veto serve: {exc}", file=sys.stderr)
        return 2
    if not is_loopback(host):
        log.warning(
            "binding %s: the Veto API is unauthenticated and reachable from other machines",
            host,
        )
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(engine, _PlaceholderStore()),
            host=host,
            port=port,
            log_config=None,
            access_log=False,
        )
    )
    try:
        server.run()
    except SystemExit as exc:
        # uvicorn exits with its own status (3 on a bind failure) after logging why.
        # Spec section 13 defines only 0, 1 and 2, so any failure becomes 1.
        return 0 if exc.code in (0, None) else 1
    return 0 if server.started else 1


def _validate(policies: str) -> int:
    """Load and compile every policy. Print a one-line summary, or the first error."""
    try:
        engine = Engine.from_policy_set(load_policies(policies))
    except PolicyError as exc:
        print(f"veto validate: {exc}", file=sys.stderr)
        return 2
    print(f"ok: {len(engine.policies)} policies, {engine.policy_version}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "serve":
        return _serve(args.addr)
    if args.command == "validate":
        return _validate(args.policies)
    print(f"veto {args.command}: not implemented yet", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
