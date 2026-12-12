"""`veto auto`: say how much Veto may change by itself, and see what it did (D-051 to D-054).

The checks here only save a round trip; the server checks every limit again.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from typing import Any

import httpx

from veto import approvals_cli
from veto.auto.limits import AutoLimits

PROG = "veto auto"
MODES = ("manual", "suggest", "bounded")
STATUSES = ("watching", "confirmed", "rolled_back", "superseded")
# flag -> (limit key, kind)
_NUMBERS = {
    "min_feedback": "whole", "min_checks": "whole", "min_shadow_minutes": "whole",
    "watch_minutes": "whole", "min_watch_calls": "whole", "max_error_rate": "rate",
    "max_mix_shift": "rate",
}  # fmt: skip


def add_parser(sub: Any) -> None:
    root = sub.add_parser("auto", help="what Veto may change by itself, tool by tool")
    root.add_argument(
        "--url",
        default=os.environ.get("VETO_URL") or approvals_cli.DEFAULT_URL,
        help="the Veto server (env VETO_URL); the token is read from VETO_ADMIN_TOKEN",
    )
    actions = root.add_subparsers(dest="auto_command", required=True)
    lst = actions.add_parser("list", help="the tools that have a setting")
    lst.add_argument("--json", action="store_true")
    show = actions.add_parser("show", help="one tool's mode and limits")
    show.add_argument("tool")
    show.add_argument("--json", action="store_true")
    put = actions.add_parser("set", help="set a tool's mode and limits")
    put.add_argument("tool")
    put.add_argument("--mode", required=True, choices=MODES)
    put.add_argument(
        "--equals", action="append", default=[], metavar="ARG=V1,V2",
        help="the scope must pin ARG to one of these values (repeatable)",
    )  # fmt: skip
    put.add_argument(
        "--ceiling", action="append", default=[], metavar="ARG=N",
        help="the scope must cap ARG at N or less (repeatable)",
    )  # fmt: skip
    for key in _NUMBERS:
        put.add_argument("--" + key.replace("_", "-"), dest=key, default=None, metavar="N")
    put.add_argument("--actor", default=None, help="default: your OS user")
    acts = actions.add_parser("activations", help="what was activated automatically")
    acts.add_argument("--tool", default=None)
    acts.add_argument("--status", choices=STATUSES, default=None)
    acts.add_argument("--json", action="store_true")
    run = actions.add_parser("run", help="run one pass now")
    run.add_argument("--dry-run", action="store_true", help="say what would happen, change nothing")


def _fail(message: str, code: int = 2) -> int:
    print(f"{PROG}: {message}", file=sys.stderr)
    return code


def _scalar(text: str) -> Any:
    for kind in (int, float):
        try:
            return kind(text)
        except ValueError:
            continue
    return text


def _pairs(items: list[str], flag: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items:
        name, sep, value = item.partition("=")
        if not sep or not name or not value:
            raise ValueError(f"{flag} wants ARG=VALUE, got {item[:40]!r}")
        out[name] = value
    return out


def _limits_from_flags(args: argparse.Namespace, current: dict[str, Any]) -> dict[str, Any]:
    """The stored limits with whatever the flags name replaced. Raises ValueError."""
    limits = dict(current)
    equals = {k: list(v) for k, v in (limits.get("equals") or {}).items()}
    for arg, raw in _pairs(args.equals, "--equals").items():
        equals[arg] = [_scalar(v) for v in raw.split(",") if v]
    ceilings = dict(limits.get("ceilings") or {})
    for arg, raw in _pairs(args.ceiling, "--ceiling").items():
        try:
            ceilings[arg] = float(raw) if "." in raw else int(raw)
        except ValueError:
            raise ValueError(f"--ceiling {arg} wants a number, got {raw[:40]!r}") from None
    if equals:
        limits["equals"] = equals
    if ceilings:
        limits["ceilings"] = ceilings
    for key, kind in _NUMBERS.items():
        raw = getattr(args, key)
        if raw is None:
            continue
        flag = "--" + key.replace("_", "-")
        try:
            limits[key] = int(raw) if kind == "whole" else float(raw)
        except ValueError:
            raise ValueError(f"{flag} wants a number, got {str(raw)[:40]!r}") from None
    if limits:
        AutoLimits.parse(limits)  # the same checks the server makes
    if args.mode == "bounded" and not limits.get("equals") and not limits.get("ceilings"):
        raise ValueError("bounded needs at least one --equals or --ceiling")
    return limits


def describe(s: dict[str, Any]) -> list[str]:
    """Plain lines for one setting."""
    lines = [f"{s['tool']}: {s['mode']}"]
    limits = s.get("limits") or {}
    for arg, values in sorted((limits.get("equals") or {}).items()):
        lines.append(f"  {arg} must be one of {', '.join(json.dumps(v) for v in values)}")
    for arg, ceiling in sorted((limits.get("ceilings") or {}).items()):
        lines.append(f"  {arg} at most {ceiling:g}")
    rest = {k: v for k, v in limits.items() if k not in ("equals", "ceilings")}
    if rest:
        lines.append("  " + ", ".join(f"{k} {v}" for k, v in rest.items()))
    if s.get("updated_by"):
        lines.append(f"  set by {s['updated_by']} at {s['updated_at']}")
    return lines


def run_auto(args: argparse.Namespace) -> int:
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
            cmd = args.auto_command
            if cmd == "list":
                return _list(c, args.json)
            if cmd == "show":
                return _show(c, args.tool, args.json)
            if cmd == "set":
                return _set(c, args)
            if cmd == "activations":
                return _activations(c, args.tool, args.status, args.json)
            return _run(c, args.dry_run)
    except httpx.TransportError as exc:
        return _fail(f"cannot reach {args.url} ({type(exc).__name__})", 1)


def _list(c: httpx.Client, as_json: bool) -> int:
    data = approvals_cli._json(c.get("/v1/auto"), PROG)
    if data is None:
        return 1
    if as_json:
        print(json.dumps(data, indent=2, allow_nan=False))
        return 0
    tools = data.get("tools", [])
    if not tools:
        print("no tool has a setting: every tool is manual")
        return 0
    for s in tools:
        print("\n".join(describe(s)))
    return 0


def _show(c: httpx.Client, tool: str, as_json: bool) -> int:
    data = approvals_cli._json(c.get(f"/v1/auto/{tool}"), PROG)
    if data is None:
        return 1
    print(json.dumps(data, indent=2, allow_nan=False) if as_json else "\n".join(describe(data)))
    return 0


def _set(c: httpx.Client, args: argparse.Namespace) -> int:
    current = approvals_cli._json(c.get(f"/v1/auto/{args.tool}"), PROG)
    if current is None:
        return 1
    try:
        limits = _limits_from_flags(args, current.get("limits") or {})
    except ValueError as exc:
        return _fail(str(exc))
    body = {"mode": args.mode, "limits": limits, "actor": args.actor or getpass.getuser()}
    data = approvals_cli._json(c.put(f"/v1/auto/{args.tool}", json=body), PROG)
    if data is None:
        return 1
    print("\n".join(describe(data)))
    return 0


def _activations(c: httpx.Client, tool: str | None, status: str | None, as_json: bool) -> int:
    params = {k: v for k, v in (("tool", tool), ("status", status)) if v}
    data = approvals_cli._json(c.get("/v1/auto/activations", params=params or None), PROG)
    if data is None:
        return 1
    if as_json:
        print(json.dumps(data, indent=2, allow_nan=False))
        return 0
    rows = data.get("activations", [])
    if not rows:
        print("no automatic activations")
        return 0
    for a in rows:
        print(
            f"{a['id']}  {a['status']:<11}  {a['tool']}  {a['version']}"
            f"  at {a['activated_at']}  watched until {a['watch_until']}"
        )
        if a.get("close_reason"):
            print(f"  {a['close_reason']}")
    return 0


def _run(c: httpx.Client, dry: bool) -> int:
    data = approvals_cli._json(c.post("/v1/auto/run", json={"dry_run": dry}), PROG)
    if data is None:
        return 1
    outcomes = data.get("outcomes", [])
    if not outcomes:
        print("nothing to do")
        return 0
    for o in outcomes:
        print(f"{o['kind']:<14}  {o['tool']}  {o['detail']}")
    return 0
