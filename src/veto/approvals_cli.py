"""`veto approvals list|approve|deny`: the admin's side of held calls, over the HTTP API."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from typing import Any

import httpx

from veto.feedback import SCOPES

DEFAULT_URL = "http://127.0.0.1:8080"
MAX_ARGS_WIDTH = 70

# Tests set this to a MockTransport. In normal use it stays None.
_transport: httpx.BaseTransport | None = None


def add_parser(sub: Any) -> None:
    """Register `approvals` and its three subcommands on the main parser."""
    approvals = sub.add_parser("approvals", help="list, approve or deny calls held for approval")
    # Not a flag: a token on the command line ends up in shell history and `ps`.
    approvals.add_argument(
        "--url",
        default=os.environ.get("VETO_URL") or DEFAULT_URL,
        help="the Veto server (env VETO_URL); the token is read from VETO_ADMIN_TOKEN",
    )
    actions = approvals.add_subparsers(dest="approvals_command", required=True)
    actions.add_parser("list", help="calls waiting for a decision, oldest first")
    for verb in ("approve", "deny"):
        p = actions.add_parser(verb, help=f"{verb} one held call")
        p.add_argument("call_id")
        p.add_argument("--reviewer", default=None, help="who is deciding (default: your OS user)")
        p.add_argument("--reason", default="", help="why, shown to the agent if it waits")
        p.add_argument(
            "--scope",
            required=True,
            choices=SCOPES,
            help="what this decision means: this_call (just this once), category (calls like "
            "it, with --max/--equals/--agent) or suggest (feedback for a later rule proposal)",
        )
        p.add_argument(
            "--max",
            action="append",
            default=[],
            metavar="NAME=NUMBER",
            help="category: this argument is at most NUMBER (repeatable)",
        )
        p.add_argument(
            "--equals",
            action="append",
            default=[],
            metavar="NAME=VALUE",
            help="category: this argument is exactly VALUE (a number or true/false is read as "
            "such; repeatable)",
        )
        p.add_argument("--agent", default=None, help="category: only this agent id")


def run_approvals(args: argparse.Namespace) -> int:
    """Exit 0 done, 1 the server refused or could not be reached, 2 no admin token set."""
    token = os.environ.get("VETO_ADMIN_TOKEN")
    if not token:
        print("veto approvals: set VETO_ADMIN_TOKEN to the server's admin token", file=sys.stderr)
        return 2
    headers = {"Authorization": f"Bearer {token}"}
    body: dict[str, Any] = {}
    if args.approvals_command != "list":
        try:
            body = _intent(args)
        except ValueError as exc:
            print(f"veto approvals: {exc}", file=sys.stderr)
            return 2
    try:
        with httpx.Client(
            base_url=args.url, headers=headers, timeout=10.0, transport=_transport
        ) as c:
            if args.approvals_command == "list":
                return _list(c)
            reviewer = args.reviewer or getpass.getuser()
            return _decide(c, args.approvals_command, args.call_id, reviewer, args.reason, body)
    except httpx.TransportError as exc:
        print(f"veto approvals: cannot reach {args.url} ({type(exc).__name__})", file=sys.stderr)
        return 1


def _split(item: str, flag: str) -> tuple[str, str]:
    name, sep, value = item.partition("=")
    if not sep or not name or not value:
        raise ValueError(f"{flag} needs NAME=VALUE, for example {flag} amount=500: {item!r}")
    return name, value


def _scalar(text: str) -> Any:
    try:
        value = json.loads(text)
    except ValueError:
        return text
    return value if isinstance(value, bool | int | float) else text


def _intent(args: argparse.Namespace) -> dict[str, Any]:
    """The scope and conditions to send. Raises ValueError for flags that cannot work."""
    body: dict[str, Any] = {"scope": args.scope}
    given = bool(args.max or args.equals or args.agent)
    if args.scope != "category":
        if given:
            raise ValueError(
                f"--max, --equals and --agent only go with --scope category, not {args.scope}"
            )
        return body
    if not given:
        raise ValueError("--scope category needs at least one of --max, --equals or --agent")
    conditions: dict[str, Any] = {}
    if args.max:
        conditions["arg_max"] = {}
        for item in args.max:
            name, value = _split(item, "--max")
            try:
                conditions["arg_max"][name] = float(value) if "." in value else int(value)
            except ValueError:
                raise ValueError(f"--max {name} must be a number, got {value!r}") from None
    if args.equals:
        conditions["arg_equals"] = {
            n: _scalar(v) for n, v in (_split(i, "--equals") for i in args.equals)
        }
    if args.agent:
        conditions["agent_id"] = args.agent
    body["conditions"] = conditions
    return body


def _json(resp: httpx.Response, prog: str = "veto approvals") -> dict[str, Any] | None:
    """The body as an object, or None after printing why it is not one."""
    if resp.status_code >= 400:
        code, message = f"http_{resp.status_code}", resp.reason_phrase
        try:
            err = resp.json()["error"]
            code, message = str(err["code"]), str(err["message"])
        except (ValueError, KeyError, TypeError):
            pass
        print(f"{prog}: {resp.status_code} {code}: {message}", file=sys.stderr)
        return None
    try:
        data = resp.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):
        print(f"{prog}: unexpected answer from the server (not JSON)", file=sys.stderr)
        return None
    return data


def _list(client: httpx.Client) -> int:
    data = _json(client.get("/v1/approvals"))
    if data is None:
        return 1
    items = data.get("approvals")
    if not isinstance(items, list):
        print("veto approvals: unexpected answer from the server", file=sys.stderr)
        return 1
    if not items:
        print("no pending approvals")
        return 0
    for item in items:
        reasons = " ".join(v["message"] for v in item.get("violations", []))
        line = f"{item['call_id']}  {item['tool']}  {_args(item.get('args', {}))}"
        print(f"{line}  {reasons}".rstrip())
    return 0


def _args(args: dict[str, Any]) -> str:
    text = " ".join(f"{k}={v}" for k, v in sorted(args.items()))
    return text if len(text) <= MAX_ARGS_WIDTH else text[: MAX_ARGS_WIDTH - 1] + "…"


def _decide(
    client: httpx.Client,
    verb: str,
    call_id: str,
    reviewer: str,
    reason: str,
    intent: dict[str, Any],
) -> int:
    body = {"reviewer": reviewer, "reason": reason, **intent}
    resp = client.post(f"/v1/calls/{call_id}/{verb}", json=body)
    data = _json(resp)
    if data is None:
        return 1
    print(f"{data.get('status', verb)} {call_id} ({data.get('tool', '?')}) by {reviewer}")
    return 0
