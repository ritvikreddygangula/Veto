"""Run every command on the quickstart page, in a clean virtualenv, and check what it prints.

    python scripts/check_quickstart.py --wheels dist     # packages built from this checkout
    python scripts/check_quickstart.py --pypi            # what a visitor would install today

The page (ui/src/pages/start.astro) and this script read one file, ui/src/data/quickstart.json,
so the page cannot show a command that is not run here. Each block says how it runs:

  bash        run it, it must exit 0
  background  start a server, wait for /healthz, stop the previous one first
  python      run it and keep what it prints
  expect      what the previous python block must have printed, exactly
  file        write the block to the path in its label

The page shows the default address; the script runs on its own port and swaps it in.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "ui" / "src" / "data" / "quickstart.json"
PAGE_ADDR = "127.0.0.1:8080"


class QuickstartError(Exception):
    pass


@dataclass
class Context:
    cwd: Path
    env: dict[str, str]
    port: int
    python: str
    wheels: Path | None = None
    server: subprocess.Popen[bytes] | None = field(default=None, repr=False)
    last_output: str = ""
    snippets: int = 0

    def environ(self) -> dict[str, str]:
        # A clean start: nothing from the caller's own Veto setup leaks into the run.
        base = {k: v for k, v in os.environ.items() if not k.startswith("VETO_")}
        return {**base, **self.env, "VETO_ADDR": f"127.0.0.1:{self.port}", "PYTHONUNBUFFERED": "1"}

    def sub(self, text: str) -> str:
        text = text.replace(PAGE_ADDR, f"127.0.0.1:{self.port}")
        if self.wheels is not None:
            text = text.replace("pip install ", f"pip install --find-links {self.wheels} ")
        return text


def load_blocks(path: Path = DATA) -> list[dict[str, str]]:
    steps = json.loads(path.read_text())["steps"]
    return [b for s in steps for b in s["blocks"]]


def run_blocks(blocks: list[dict[str, str]], ctx: Context) -> None:
    try:
        for i, block in enumerate(blocks, start=1):
            _run(block, ctx, i)
    finally:
        _stop(ctx)


def _fail(block: dict[str, str], why: str, detail: str = "") -> QuickstartError:
    shown = block["code"].strip().splitlines()[0]
    return QuickstartError(f"{block['label']} block {shown!r}: {why}\n{detail}".rstrip())


def _run(block: dict[str, str], ctx: Context, n: int) -> None:
    kind, code = block["run"], block["code"]
    print(f"[{n}] {kind}: {code.strip().splitlines()[0]}", flush=True)
    if kind == "bash":
        done = subprocess.run(
            ["bash", "-ec", ctx.sub(code)],
            cwd=ctx.cwd,
            env=ctx.environ(),
            capture_output=True,
            text=True,
            timeout=600,
        )
        if done.returncode != 0:
            raise _fail(block, f"exit {done.returncode}", done.stdout + done.stderr)
    elif kind == "background":
        _stop(ctx)
        ctx.server = subprocess.Popen(
            ["bash", "-c", ctx.sub(code)],
            cwd=ctx.cwd,
            env=ctx.environ(),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        _wait_healthy(ctx, block)
    elif kind == "python":
        ctx.snippets += 1
        script = ctx.cwd / f"snippet_{ctx.snippets}.py"
        script.write_text(ctx.sub(code))
        done = subprocess.run(
            [ctx.python, str(script)],
            cwd=ctx.cwd,
            env=ctx.environ(),
            capture_output=True,
            text=True,
            timeout=120,
        )
        if done.returncode != 0:
            raise _fail(block, f"exit {done.returncode}", done.stdout + done.stderr)
        ctx.last_output = done.stdout
    elif kind == "expect":
        want, got = ctx.sub(code).strip(), ctx.last_output.strip()
        if want != got:
            raise _fail(block, "the page and the real output differ", f"page: {want}\nreal: {got}")
    elif kind == "file":
        target = ctx.cwd / block["label"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(ctx.sub(code) + "\n")
    else:
        raise _fail(block, f"unknown run kind {kind!r}")


def _wait_healthy(ctx: Context, block: dict[str, str]) -> None:
    assert ctx.server is not None
    url = f"http://127.0.0.1:{ctx.port}/healthz"
    for _ in range(150):
        if ctx.server.poll() is not None:
            out = ctx.server.stdout.read().decode() if ctx.server.stdout else ""
            raise _fail(block, "the server exited", out)
        try:
            with urllib.request.urlopen(url, timeout=1):
                return
        except OSError:
            time.sleep(0.2)
    raise _fail(block, "the server did not answer /healthz in 30 seconds")


def _stop(ctx: Context) -> None:
    server, ctx.server = ctx.server, None
    if server is None or server.poll() is not None:
        return
    os.killpg(server.pid, signal.SIGTERM)
    try:
        server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(server.pid, signal.SIGKILL)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--wheels", type=Path, help="folder with veto_server and veto_guard wheels")
    source.add_argument("--pypi", action="store_true", help="install what PyPI serves today")
    parser.add_argument("--port", type=int, default=18080)
    args = parser.parse_args(argv)
    work = Path(tempfile.mkdtemp(prefix="quickstart-"))
    try:
        venv = work / "venv"
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        env: dict[str, Any] = {
            "PATH": f"{venv / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "VIRTUAL_ENV": str(venv),
        }
        cwd = work / "project"
        cwd.mkdir()
        ctx = Context(
            cwd=cwd,
            env=env,
            port=args.port,
            python=str(venv / "bin" / "python"),
            wheels=args.wheels.resolve() if args.wheels else None,
        )
        blocks = load_blocks()
        run_blocks(blocks, ctx)
        print(f"quickstart ok: {len(blocks)} blocks ran in a clean virtualenv")
        return 0
    except QuickstartError as exc:
        print(f"QUICKSTART FAILED\n{exc}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
