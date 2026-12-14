"""Install a built wheel in a clean venv, start it with no rules folder, block a bad refund.

    python3 scripts/smoke_wheel.py dist/veto_server-0.1.0-py3-none-any.whl

Proves what a stranger gets from `pip install veto-server`: the starter rules are inside the
package and `veto serve` works from an empty folder. Needs uv on PATH. Exits 1 on any failure.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def post(url: str, body: dict[str, object]) -> dict[str, object]:
    req = urllib.request.Request(
        url, json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=5) as r:
        data: dict[str, object] = json.load(r)
    return data


def main(wheel: str) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        venv, work = Path(tmp, "venv"), Path(tmp, "empty")
        work.mkdir()
        subprocess.run(["uv", "venv", str(venv), "--python", "3.12"], check=True)
        subprocess.run(
            ["uv", "pip", "install", "--python", str(venv / "bin" / "python"), wheel], check=True
        )
        port = free_port()
        server = subprocess.Popen(
            [str(venv / "bin" / "veto"), "serve", "--addr", f"127.0.0.1:{port}"],
            cwd=work,
            stderr=subprocess.PIPE,
        )
        try:
            base = f"http://127.0.0.1:{port}"
            for _ in range(100):
                try:
                    urllib.request.urlopen(f"{base}/healthz", timeout=1)
                    break
                except OSError:
                    time.sleep(0.2)
            else:
                print("server did not start", file=sys.stderr)
                return 1
            call = {
                "run_id": "smoke",
                "tool": "issue_refund",
                "args": {"order_id": "A-1", "amount": 900.0},
            }
            decision = post(f"{base}/v1/check", call)["decision"]
            if decision != "block":
                print(f"expected block, got {decision}", file=sys.stderr)
                return 1
            print("ok: a refund of 900 was blocked by the bundled starter rules")
            with urllib.request.urlopen(f"{base}/ui", timeout=5) as page:
                csp = page.headers.get("content-security-policy", "")
                if "default-src 'self'" not in csp or b"/ui/app.js" not in page.read():
                    print("dashboard missing or CSP weak", file=sys.stderr)
                    return 1
            print("ok: /ui is served with a strict CSP")
            return 0
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
