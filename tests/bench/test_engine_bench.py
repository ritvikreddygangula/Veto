"""Engine evaluate baseline. Skipped in `make test`; run with `make bench`.

Numbers from this file go into docs only through the benchmarks branch, with the
command, hardware and date next to them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

from veto.engine import Attempt, Call, Engine, HistoryEntry, RunState
from veto.policy import load_policies

BASE = datetime(2026, 11, 29, tzinfo=UTC)


def _state(size: int) -> RunState:
    history = [
        HistoryEntry(
            call_id=f"c{i}",
            tool="lookup_order",
            args={"order_id": f"A-{i}"},
            status="succeeded",
            result={"order_id": f"A-{i}", "total": 42.5},
            at=BASE + timedelta(seconds=i),
        )
        for i in range(size)
    ]
    attempts = [Attempt(h.tool, h.args, "allow", h.at) for h in history]
    return RunState(run_id="bench", started_at=BASE, history=history, attempts=attempts)


@pytest.mark.parametrize("history", [0, 100])
def test_bench_evaluate(benchmark: BenchmarkFixture, history: int) -> None:
    engine = Engine.from_policy_set(load_policies("policies/starter.yaml"))
    state = _state(history)
    call = Call("bench", "agent", "issue_refund", {"order_id": "A-0", "amount": 42.5})
    now = BASE + timedelta(hours=1)
    decision = benchmark(engine.evaluate, call, state, now)
    assert decision.decision in ("allow", "block")
