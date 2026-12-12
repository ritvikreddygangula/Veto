"""`veto shadow set|clear|report`: the shadow candidate, over the admin HTTP API."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from typing import Any

import httpx

from veto import approvals_cli

PROG = "veto shadow"


def add_parser(sub: Any) -> None:
    shadow = sub.add_parser("shadow", help="evaluate a stored rule set next to the active one")
    shadow.add_argument(
        "--url",
        default=os.environ.get("VETO_URL") or approvals_cli.DEFAULT_URL,
        help="the Veto server (env VETO_URL); the token is read from VETO_ADMIN_TOKEN",
    )
    actions = shadow.add_subparsers(dest="shadow_command", required=True)
    setter = actions.add_parser("set", help="make a stored version the shadow candidate")
    setter.add_argument("version")
    setter.add_argument("--actor", default=None, help="default: your OS user")
    clear = actions.add_parser("clear", help="stop shadowing")
    clear.add_argument("--actor", default=None, help="default: your OS user")
    report = actions.add_parser("report", help="where the candidate and the active rules differ")
    report.add_argument("--version", default=None, help="default: the current candidate")
    report.add_argument("--json", action="store_true", help="print the server's answer as JSON")


def _fail(message: str, code: int = 2) -> int:
    print(f"{PROG}: {message}", file=sys.stderr)
    return code


def run_shadow(args: argparse.Namespace) -> int:
    token = os.environ.get("VETO_ADMIN_TOKEN")
    if not token:
        return _fail("set VETO_ADMIN_TOKEN to the server's admin token")
    try:
        with httpx.Client(
            base_url=args.url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=15.0,
            transport=approvals_cli._transport,
        ) as c:
            if args.shadow_command == "report":
                return _report(c, args.version, args.json)
            version = args.version if args.shadow_command == "set" else None
            body = {"version": version, "actor": args.actor or getpass.getuser()}
            data = approvals_cli._json(c.post("/v1/shadow", json=body), PROG)
    except httpx.TransportError as exc:
        return _fail(f"cannot reach {args.url} ({type(exc).__name__})", 1)
    if data is None:
        return 1
    print(f"shadow candidate: {data.get('candidate') or 'none'}")
    return 0


def _report(c: httpx.Client, version: str | None, as_json: bool) -> int:
    params = {"version": version} if version else None
    data = approvals_cli._json(c.get("/v1/shadow", params=params), PROG)
    if data is None:
        return 1
    if as_json:
        print(json.dumps(data, indent=2, allow_nan=False))
        return 0
    rep = data.get("report")
    if rep is None:
        print(f"no candidate (active {data.get('active')})")
        return 0
    print(f"candidate {rep['version']} against active {data.get('active')}")
    print(f"{rep['checks']} checks, {rep['disagreements']} disagreements")
    if rep["first_at"]:
        print(f"from {rep['first_at']} to {rep['last_at']}")
    if rep["by_change"]:
        print("changes:")
        for change, n in sorted(rep["by_change"].items(), key=lambda kv: (-kv[1], kv[0])):
            print(f"  {n:>5}  {change}")
    if rep["by_rule"]:
        print("rules that fire on one side only:")
        for rule, n in sorted(rep["by_rule"].items(), key=lambda kv: (-kv[1], kv[0])):
            print(f"  {n:>5}  {rule}")
    if rep["truncated"]:
        print("(more disagreements than were read: the counts above cover the newest)")
    if rep["samples"]:
        print("newest:")
        for s in rep["samples"]:
            print(
                f"  {s['call_id']}  {s['run_id']}  {s['tool']}  "
                f"{s['active_decision']} -> {s['candidate_decision']}"
            )
    return 0
