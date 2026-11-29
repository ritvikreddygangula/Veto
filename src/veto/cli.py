"""Command line entry point: veto serve | validate | test."""

from __future__ import annotations

import argparse
import logging
import os
import sys

import uvicorn

from veto.api.app import create_app
from veto.logging import configure_logging

log = logging.getLogger("veto")

DEFAULT_ADDR = "127.0.0.1:8080"


def parse_addr(addr: str) -> tuple[str, int]:
    """Split "host:port" into (host, port). Raise ValueError naming the bad addr."""
    host, sep, port_text = addr.rpartition(":")
    if not sep or not host or not port_text.isdigit() or not 0 < int(port_text) < 65536:
        raise ValueError(f"addr must look like host:port, got {addr!r}")
    return host, int(port_text)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="veto", description="Policy checks for agent tool calls.")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the HTTP API")
    serve.add_argument("--addr", default=os.environ.get("VETO_ADDR", DEFAULT_ADDR))

    sub.add_parser("validate", help="validate policy files")
    sub.add_parser("test", help="replay labeled traces against policies")
    return parser


def _serve(addr: str) -> int:
    try:
        host, port = parse_addr(addr)
    except ValueError as exc:
        print(f"veto: {exc}", file=sys.stderr)
        return 2
    configure_logging()
    server = uvicorn.Server(uvicorn.Config(create_app(), host=host, port=port, log_config=None))
    try:
        server.run()
    except SystemExit as exc:
        # uvicorn exits with status 1 after logging why it could not bind.
        return exc.code if isinstance(exc.code, int) else 1
    return 0 if server.started else 1


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "serve":
        return _serve(args.addr)
    print(f"veto {args.command}: not implemented yet", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
