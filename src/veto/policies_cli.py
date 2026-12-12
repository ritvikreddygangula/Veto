"""`veto policies list|diff|publish|rollback`: rule-set versions, over the admin HTTP API."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from typing import Any
from urllib.parse import quote

import httpx

from veto import approvals_cli
from veto.engine import Engine
from veto.policy import PolicyError, dump_policies, load_policies, parse_policies
from veto.policy.diff import diff_policies


def add_parser(sub: Any) -> None:
    policies = sub.add_parser("policies", help="list, diff, publish or roll back rule versions")
    policies.add_argument(
        "--url",
        default=os.environ.get("VETO_URL") or approvals_cli.DEFAULT_URL,
        help="the Veto server (env VETO_URL); the token is read from VETO_ADMIN_TOKEN",
    )
    actions = policies.add_subparsers(dest="policies_command", required=True)
    actions.add_parser("list", help="stored versions, newest first; the active one is starred")
    diff = actions.add_parser("diff", help="what changed between two versions")
    diff.add_argument("old")
    diff.add_argument("new", nargs="?", default=None, help="default: the active version")
    publish = actions.add_parser("publish", help="publish a rule file or directory")
    publish.add_argument("path")
    publish.add_argument("--author", default=None, help="default: your OS user")
    publish.add_argument(
        "--parent",
        default=None,
        help="the version you started from; a 409 means someone published since. "
        "Default: the version active now",
    )
    rollback = actions.add_parser("rollback", help="make an earlier version active again")
    rollback.add_argument("version")
    rollback.add_argument("--actor", default=None, help="default: your OS user")


def _fail(message: str, code: int = 2) -> int:
    print(f"veto policies: {message}", file=sys.stderr)
    return code


def run_policies(args: argparse.Namespace) -> int:
    token = os.environ.get("VETO_ADMIN_TOKEN")
    if not token:
        return _fail("set VETO_ADMIN_TOKEN to the server's admin token")
    body: dict[str, Any] | None = None
    if args.policies_command == "publish":
        try:
            body = _local_body(args.path)
        except PolicyError as exc:
            return _fail(str(exc))
    try:
        with httpx.Client(
            base_url=args.url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=15.0,
            transport=approvals_cli._transport,
        ) as c:
            if args.policies_command == "list":
                return _list(c)
            if args.policies_command == "diff":
                return _diff(c, args.old, args.new)
            if args.policies_command == "publish":
                assert body is not None
                return _publish(c, body, args.author or getpass.getuser(), args.parent)
            actor = args.actor or getpass.getuser()
            return _rollback(c, args.version, actor)
    except httpx.TransportError as exc:
        return _fail(f"cannot reach {args.url} ({type(exc).__name__})", 1)


def _local_body(path: str) -> dict[str, Any]:
    """Load and compile the rules here first, so a bad rule never leaves the machine."""
    loaded = load_policies(path)
    if not loaded.policies:
        raise PolicyError(path, None, "a rule set needs at least one rule")
    Engine.from_policy_set(loaded)
    return {"policies": dump_policies(loaded.policies)}


def _get(c: httpx.Client, path: str) -> dict[str, Any] | None:
    return approvals_cli._json(c.get(path), "veto policies")


def _url(version: str) -> str:
    return "/v1/policies/" + quote(version, safe=":")


def _list(c: httpx.Client) -> int:
    data = _get(c, "/v1/policies/versions")
    if data is None:
        return 1
    versions = data.get("versions") or []
    if not versions:
        print("no versions")
        return 0
    for v in versions:
        star = "*" if v["version"] == data.get("active") else " "
        rules = "?" if v.get("rules") is None else v["rules"]
        print(f"{star} {v['version']}  {v['author']}  {v['created_at']}  {rules} rules")
    return 0


def _content(c: httpx.Client, version: str) -> Any:
    data = _get(c, _url(version))
    if data is None:
        return None
    return parse_policies(str(data["content"]), f"version {version}")


def _diff(c: httpx.Client, old: str, new: str | None) -> int:
    if new is None:
        listing = _get(c, "/v1/policies/versions")
        if listing is None:
            return 1
        new = listing.get("active")
        if not new:
            return _fail("no version is active yet", 1)
    try:
        before, after = _content(c, old), _content(c, new)
    except PolicyError as exc:
        return _fail(f"a stored version could not be read: {exc.reason}", 1)
    if before is None or after is None:
        return 1
    changes = diff_policies(before, after)
    if not changes:
        print("no differences")
        return 0
    for ch in changes:
        what = f"({', '.join(ch.fields)})" if ch.fields else ""
        line = f"{ch.kind:<8} {ch.rule_id}" + (f" {what}" if what else "")
        print(line + (" [LOCKED]" if ch.locked else ""))
    return 0


def _publish(c: httpx.Client, body: dict[str, Any], author: str, parent: str | None) -> int:
    if parent is None:
        listing = _get(c, "/v1/policies/versions")
        if listing is None:
            return 1
        parent = listing.get("active")
        if not parent:
            return _fail("no version is active yet; the server seeds one when it starts", 1)
        print(f"publishing over {parent}")
    data = approvals_cli._json(
        c.post("/v1/policies", json={**body, "author": author, "parent": parent}),
        "veto policies",
    )
    if data is None:
        return 1
    print(f"published {data['version']} ({data['rules']} rules) by {author}")
    if data.get("locked_changed"):
        print(f"locked rules changed: {', '.join(data['locked_changed'])}")
    return 0


def _rollback(c: httpx.Client, version: str, actor: str) -> int:
    data = approvals_cli._json(
        c.post(_url(version) + "/activate", json={"actor": actor}), "veto policies"
    )
    if data is None:
        return 1
    print(f"active is now {data['version']}")
    return 0
