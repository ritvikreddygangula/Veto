"""`veto init`: starter rules and a private .env in a folder, and what to do next."""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path
from typing import Any

PROG = "veto init"

NEXT_STEPS = """\
Wrote {rules} and {env}. The admin token is in .env; keep that file private.

1. Start Veto (it reads .env itself):

     veto serve

2. Put it in front of a tool in your agent (pip install veto-guard):

     from veto_guard import Veto

     run = Veto("http://127.0.0.1:8080", agent_id="my-agent").start_run()

     @run.guard
     def issue_refund(order_id: str, amount: float): ...

3. Not ready to block anything? Watch first, block later:

     VETO_MODE=observe veto serve

Held calls wait for you: `veto approvals list`.
"""


def add_parser(sub: Any) -> None:
    init = sub.add_parser("init", help="write starter rules and a .env with an admin token")
    init.add_argument("--dir", default=".", help="the folder to set up (default: here)")
    init.add_argument("--force", action="store_true", help="overwrite files that already exist")


def run_init(args: argparse.Namespace) -> int:
    from veto.cli import bundled_policies

    root = Path(args.dir)
    rules = root / "policies" / "starter.yaml"
    env = root / ".env"
    existing = [str(p) for p in (rules, env) if p.exists()]
    if existing and not args.force:
        print(
            f"{PROG}: {', '.join(existing)} already exists; nothing was written."
            " Use --force to overwrite.",
            file=sys.stderr,
        )
        return 1
    rules.parent.mkdir(parents=True, exist_ok=True)
    rules.write_bytes((bundled_policies() / "starter.yaml").read_bytes())
    # Create the file private from the start, so the token is never briefly world-readable.
    fd = os.open(env, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"VETO_ADMIN_TOKEN={secrets.token_urlsafe(32)}\n")
    os.chmod(env, 0o600)  # O_CREAT keeps the mode of a file that already existed
    print(NEXT_STEPS.format(rules=rules, env=env))
    return 0
