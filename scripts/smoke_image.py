"""Run a Docker image of Veto and block a bad refund through it.

    python3 scripts/smoke_image.py veto:dev

Proves the image starts, answers /healthz and decides with the starter rules. Exits 1 on any
failure. Needs a running Docker daemon.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.request


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def main(image: str) -> int:
    port = free_port()
    name = f"veto-smoke-{port}"
    subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, "-p", f"127.0.0.1:{port}:8080", image],
        check=True,
        capture_output=True,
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
            print("container did not become healthy", file=sys.stderr)
            print(subprocess.run(["docker", "logs", name], capture_output=True, text=True).stderr)
            return 1
        body = {
            "run_id": "smoke",
            "tool": "issue_refund",
            "args": {"order_id": "A-1", "amount": 900.0},
        }
        req = urllib.request.Request(
            f"{base}/v1/check", json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            decision = json.load(r)["decision"]
        if decision != "block":
            print(f"expected block, got {decision}", file=sys.stderr)
            return 1
        print("ok: the image blocked a refund of 900")
        return 0
    finally:
        subprocess.run(["docker", "stop", name], capture_output=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
