import os
import signal
import socket
import subprocess
import sys
import time

import httpx
import pytest

pytestmark = pytest.mark.integration

VETO = [sys.executable, "-m", "veto.cli"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_healthy(url: str, timeout: float = 10.0) -> httpx.Response:
    deadline = time.monotonic() + timeout
    while True:
        try:
            return httpx.get(url, timeout=0.5)
        except httpx.TransportError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


def test_serve_answers_healthz_and_stops_on_sigterm() -> None:
    port = _free_port()
    proc = subprocess.Popen(
        [*VETO, "serve", "--addr", f"127.0.0.1:{port}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "VETO_ADDR": ""},
    )
    try:
        resp = _wait_healthy(f"http://127.0.0.1:{port}/healthz")
        assert resp.json() == {"status": "ok", "mode": "enforce"}
        proc.send_signal(signal.SIGTERM)
        # uvicorn shuts down gracefully, then re-raises SIGTERM so the exit status
        # tells the supervisor which signal stopped it (D-010).
        assert proc.wait(timeout=5) in (0, -signal.SIGTERM)
        assert proc.stderr is not None
        assert "Application shutdown complete" in proc.stderr.read().decode()
    finally:
        if proc.poll() is None:
            proc.kill()


def test_serve_port_in_use_exits_nonzero() -> None:
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        port = held.getsockname()[1]
        proc = subprocess.run(
            [*VETO, "serve", "--addr", f"127.0.0.1:{port}"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    assert proc.returncode == 1  # spec section 13: only 0, 1, 2 are defined
    assert "Traceback" not in proc.stderr
    assert "address already in use" in proc.stderr.lower()


def test_serve_warns_when_binding_non_loopback() -> None:
    port = _free_port()
    proc = subprocess.Popen([*VETO, "serve", "--addr", f"0.0.0.0:{port}"], stderr=subprocess.PIPE)
    try:
        _wait_healthy(f"http://127.0.0.1:{port}/healthz")
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=5)
        assert proc.stderr is not None
        assert "unauthenticated" in proc.stderr.read().decode().lower()
    finally:
        if proc.poll() is None:
            proc.kill()


def test_serve_walkthrough_end_to_end() -> None:
    """Spec section 20 Part 2: lookup, report, refund allowed; refund in a fresh run blocked."""
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [*VETO, "serve", "--addr", f"127.0.0.1:{port}", "--policies", "policies"],
        stderr=subprocess.PIPE,
    )
    try:
        _wait_healthy(f"{base}/healthz")
        with httpx.Client(base_url=base) as c:
            lookup = c.post(
                "/v1/check",
                json={"run_id": "w1", "tool": "lookup_order", "args": {"order_id": "A-1"}},
            ).json()
            assert lookup["decision"] == "allow"
            report = c.post(
                f"/v1/calls/{lookup['call_id']}/result",
                json={"status": "succeeded", "result": {"order_id": "A-1"}},
            )
            assert report.status_code == 204
            refund = c.post(
                "/v1/check",
                json={
                    "run_id": "w1",
                    "tool": "issue_refund",
                    "args": {"order_id": "A-1", "amount": 42.5},
                },
            ).json()
            assert refund["decision"] == "allow"
            run = c.get("/v1/runs/w1").json()
            assert [call["status"] for call in run["calls"]] == ["succeeded", "allowed"]
            fresh = c.post(
                "/v1/check",
                json={
                    "run_id": "w2",
                    "tool": "issue_refund",
                    "args": {"order_id": "A-1", "amount": 42.5},
                },
            ).json()
            assert fresh["decision"] == "block"
            assert fresh["violations"][0]["policy_id"] == "refund-requires-order-lookup"
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=5)


def test_a_malformed_feedback_redact_setting_exits_2_and_names_it() -> None:
    done = subprocess.run(
        [*VETO, "serve", "--addr", f"127.0.0.1:{_free_port()}"],
        capture_output=True,
        env={**os.environ, "VETO_FEEDBACK_REDACT": "card..number"},
        timeout=20,
    )
    assert done.returncode == 2
    assert b"VETO_FEEDBACK_REDACT" in done.stderr


def test_serve_redacts_feedback_and_needs_a_scope() -> None:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    auth = {"Authorization": "Bearer tok"}
    proc = subprocess.Popen(
        [*VETO, "serve", "--addr", f"127.0.0.1:{port}", "--policies", "policies"],
        stderr=subprocess.PIPE,
        env={
            **os.environ,
            "VETO_ADMIN_TOKEN": "tok",
            "VETO_FEEDBACK_REDACT": "card.number",
        },
    )
    try:
        _wait_healthy(f"{base}/healthz")
        with httpx.Client(base_url=base) as c:
            look = c.post(
                "/v1/check",
                json={"run_id": "f1", "tool": "lookup_order", "args": {"order_id": "A-1"}},
            ).json()
            done = {"status": "succeeded", "result": {"order_id": "A-1"}}
            c.post(f"/v1/calls/{look['call_id']}/result", json=done)
            args = {"order_id": "A-1", "amount": 250, "card": {"number": "4111", "last4": "1"}}
            held = c.post(
                "/v1/check", json={"run_id": "f1", "tool": "issue_refund", "args": args}
            ).json()
            url = f"/v1/calls/{held['call_id']}/approve"
            assert c.post(url, headers=auth, json={"reviewer": "d"}).status_code == 400
            ok = c.post(url, headers=auth, json={"reviewer": "d", "scope": "suggest"})
            assert ok.status_code == 200
            listing = c.get("/v1/feedback", headers=auth)
            assert "4111" not in listing.text
            assert listing.json()["feedback"][0]["args"]["card"] == {"last4": "1"}
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=5)


def test_serve_publishes_and_rolls_back_without_a_restart() -> None:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    auth = {"Authorization": "Bearer tok"}
    proc = subprocess.Popen(
        [*VETO, "serve", "--addr", f"127.0.0.1:{port}", "--policies", "policies"],
        stderr=subprocess.PIPE,
        env={**os.environ, "VETO_ADMIN_TOKEN": "tok", "VETO_POLICY_POLL": "0"},
    )
    text = (
        "version: 1\npolicies:\n  - id: no-delete\n    tools: [delete_account]\n"
        '    effect: block\n    violation: "true"\n    message: nope\n'
    )
    try:
        _wait_healthy(f"{base}/healthz")
        with httpx.Client(base_url=base) as c:

            def check(run: str) -> dict[str, str]:
                body = {"run_id": run, "tool": "delete_account", "args": {}}
                return dict(c.post("/v1/check", json=body).json())

            first = check("p1")
            assert first["decision"] == "allow"
            start = first["policy_version"]
            body = {"policies": text, "author": "dana", "parent": start}
            published = c.post("/v1/policies", headers=auth, json=body)
            assert published.status_code == 200
            blocked = check("p2")
            assert blocked["decision"] == "block"
            assert blocked["policy_version"] == published.json()["version"]
            back = c.post(f"/v1/policies/{start}/activate", headers=auth, json={"actor": "eli"})
            assert back.status_code == 200
            again = check("p3")
            assert (again["decision"], again["policy_version"]) == ("allow", start)
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=5)
