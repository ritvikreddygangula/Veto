"""Done when: `veto init`, `veto serve` and a four-line snippet block a refund of 900 and record
it; the same call in observe mode runs, and a refund that would be held creates no approval."""

import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn
from veto_guard import Veto, VetoBlocked

from veto.api.app import create_app
from veto.cli import main
from veto.engine import Engine
from veto.policy import load_policies
from veto.state.memory import MemoryStore


@contextmanager
def _serve(root: Path, mode: str) -> Iterator[tuple[str, str]]:
    env = dict(
        line.split("=", 1) for line in (root / ".env").read_text().splitlines() if "=" in line
    )
    token = env["VETO_ADMIN_TOKEN"]
    engine = Engine.from_policy_set(load_policies(root / "policies"))
    app = create_app(engine, MemoryStore(), admin_token=token, mode=mode)  # type: ignore[arg-type]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}", token
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_init_serve_and_four_lines_block_a_refund_of_900(tmp_path: Path) -> None:
    assert main(["init", "--dir", str(tmp_path)]) == 0
    ran: list[float] = []
    with _serve(tmp_path, "enforce") as (url, _token):
        run = Veto(url, agent_id="my-agent").start_run()

        @run.guard
        def issue_refund(order_id: str, amount: float) -> dict[str, float]:
            ran.append(amount)
            return {"amount": amount}

        with pytest.raises(VetoBlocked):
            issue_refund("A-1", 900.0)
        assert ran == []
        calls = httpx.get(f"{url}/v1/runs/{run.run_id}").json()["calls"]
        assert [(c["tool"], c["decision"]) for c in calls] == [("issue_refund", "block")]


def test_the_same_call_in_observe_mode_runs_and_records_what_would_have_happened(
    tmp_path: Path,
) -> None:
    main(["init", "--dir", str(tmp_path)])
    ran: list[float] = []
    with _serve(tmp_path, "observe") as (url, token):
        run = Veto(url, agent_id="my-agent").start_run()

        @run.guard
        def issue_refund(order_id: str, amount: float) -> dict[str, float]:
            ran.append(amount)
            return {"amount": amount}

        assert issue_refund("A-1", 900.0) == {"amount": 900.0}
        assert ran == [900.0]
        decision = run.check("issue_refund", {"order_id": "A-1", "amount": 900.0})
        assert decision.allowed and decision.observed == "block"
        held = httpx.get(f"{url}/v1/approvals", headers={"Authorization": f"Bearer {token}"})
        assert held.json()["approvals"] == []
