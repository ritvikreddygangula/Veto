"""`veto feedback list|purge`: read the stored admin decisions, and delete old ones."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import timedelta
from typing import Any

import httpx

from veto import approvals_cli
from veto.feedback import SCOPES
from veto.state.base import utc_now


def _days(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1 (0 would delete everything)")
    return value


def add_parser(sub: Any) -> None:
    feedback = sub.add_parser("feedback", help="read or purge stored approval feedback")
    feedback.add_argument(
        "--url",
        default=os.environ.get("VETO_URL") or approvals_cli.DEFAULT_URL,
        help="the Veto server (env VETO_URL); the token is read from VETO_ADMIN_TOKEN",
    )
    actions = feedback.add_subparsers(dest="feedback_command", required=True)
    lst = actions.add_parser("list", help="stored decisions, newest first")
    lst.add_argument("--tool", default=None)
    lst.add_argument("--scope", default=None, choices=SCOPES)
    lst.add_argument("--limit", type=int, default=None, help="at most this many (1 to 500)")
    purge = actions.add_parser("purge", help="delete feedback older than N days (run from cron)")
    purge.add_argument(
        "--older-than-days",
        type=_days,
        default=None,
        help="default: env VETO_FEEDBACK_RETENTION_DAYS",
    )
    purge.add_argument(
        "--database-url",
        default=os.environ.get("VETO_DATABASE_URL") or None,
        help="the Postgres database the server uses (env VETO_DATABASE_URL)",
    )


def run_feedback(args: argparse.Namespace) -> int:
    if args.feedback_command == "list":
        return _list(args)
    return _purge(args)


def _fail(message: str, code: int = 2) -> int:
    print(f"veto feedback: {message}", file=sys.stderr)
    return code


def _list(args: argparse.Namespace) -> int:
    token = os.environ.get("VETO_ADMIN_TOKEN")
    if not token:
        return _fail("set VETO_ADMIN_TOKEN to the server's admin token")
    params = {
        k: v
        for k, v in (("tool", args.tool), ("scope", args.scope), ("limit", args.limit))
        if v is not None
    }
    try:
        with httpx.Client(
            base_url=args.url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=10.0,
            transport=approvals_cli._transport,
        ) as c:
            data = approvals_cli._json(c.get("/v1/feedback", params=params), "veto feedback")
    except httpx.TransportError as exc:
        return _fail(f"cannot reach {args.url} ({type(exc).__name__})", 1)
    if data is None:
        return 1
    rows = data.get("feedback")
    if not isinstance(rows, list):
        return _fail("unexpected answer from the server", 1)
    if not rows:
        print("no feedback")
        return 0
    for r in rows:
        note = "" if r.get("learnable") else "  (not for learning)"
        print(
            f"{r['feedback_id']}  {r['outcome']}  {r['scope']}  {r['tool']}  {r['reviewer']}"
            f"  {r.get('reason', '')}{note}".rstrip()
        )
    return 0


async def _purge_db(database_url: str, days: int) -> int:
    from veto.state.postgres import PostgresStore

    store = PostgresStore(database_url, min_size=1, max_size=1, open_timeout=5.0, connect_timeout=3)
    await store.open()
    try:
        return await store.purge_feedback(utc_now() - timedelta(days=days))
    finally:
        await store.close()


def _purge(args: argparse.Namespace) -> int:
    days = args.older_than_days
    if days is None:
        raw = os.environ.get("VETO_FEEDBACK_RETENTION_DAYS")
        if not raw:
            return _fail("give --older-than-days N (or set VETO_FEEDBACK_RETENTION_DAYS)")
        try:
            days = _days(raw)
        except argparse.ArgumentTypeError as exc:
            return _fail(f"VETO_FEEDBACK_RETENTION_DAYS: {exc}")
    if not args.database_url:
        return _fail("purge needs the database: give --database-url (or set VETO_DATABASE_URL)")
    try:
        removed = asyncio.run(_purge_db(args.database_url, days))
    except Exception as exc:  # the driver may echo the URL, so name only the kind of error
        return _fail(f"cannot purge ({type(exc).__name__})", 1)
    print(f"purged {removed} feedback rows older than {days} days")
    return 0
