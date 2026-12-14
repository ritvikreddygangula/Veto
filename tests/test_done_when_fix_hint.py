"""Done when: with the starter rules, a refund with no lookup is blocked, the answer names
`lookup_order` as the next step, and what the model reads says so."""

import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from veto_guard import Veto, VetoBlocked

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import load_policies
from veto.state.memory import MemoryStore

ROOT = Path(__file__).resolve().parent.parent


@contextmanager
def _server() -> Iterator[str]:
    engine = Engine.from_policy_set(load_policies(ROOT / "policies"))
    app = create_app(engine, MemoryStore(), admin_token="t")  # type: ignore[arg-type]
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
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_a_refund_without_a_lookup_is_blocked_with_the_next_step() -> None:
    with _server() as url, Veto(url, agent_id="t", timeout=3.0) as veto:
        run = veto.start_run()

        @run.guard
        def issue_refund(order_id: str, amount: float) -> str:
            return "refunded"

        try:
            issue_refund("A-1", 20)
        except VetoBlocked as exc:
            fixes = [v.fix for v in exc.violations if v.fix]
            assert fixes and fixes[0].tool == "lookup_order"
            text = exc.for_model()
            assert "Next step: call lookup_order." in text
            assert "Take the next step, then try again" in text
        else:
            raise AssertionError("the refund should have been blocked")
