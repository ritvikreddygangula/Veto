"""One odd value stored earlier in a run must not fail every later call in that run."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from veto.engine import Attempt, Call, Engine, HistoryEntry, RunState
from veto.policy import load_policies

BASE = datetime(2026, 11, 29, tzinfo=UTC)


@pytest.fixture(scope="module")
def engine() -> Engine:
    return Engine.from_policy_set(load_policies("policies/starter.yaml"))


def _state(history: list[HistoryEntry], attempts: list[Attempt]) -> RunState:
    return RunState(run_id="r", started_at=BASE, history=history, attempts=attempts)


def test_huge_int_in_earlier_attempt_does_not_block_later_calls(engine: Engine) -> None:
    blocked = Attempt("issue_refund", {"order_id": "A-1", "amount": 2**70}, "block", BASE)
    call = Call("r", "a", "send_email", {"to": "jane@example.com"})
    decision = engine.evaluate(call, _state([], [blocked]), BASE + timedelta(seconds=5))
    assert decision.decision == "allow", decision.violations


def test_huge_int_in_earlier_result_does_not_block_later_refund(engine: Engine) -> None:
    lookup = HistoryEntry(
        "c1", "lookup_order", {"order_id": "A-1"}, "succeeded", {"tracking": 2**64}, BASE
    )
    attempt = Attempt("lookup_order", {"order_id": "A-1"}, "allow", BASE)
    call = Call("r", "a", "issue_refund", {"order_id": "A-1", "amount": 20.0})
    decision = engine.evaluate(call, _state([lookup], [attempt]), BASE + timedelta(seconds=5))
    assert decision.decision == "allow", decision.violations


def test_huge_int_in_current_call_still_fails_closed(engine: Engine) -> None:
    call = Call("r", "a", "issue_refund", {"order_id": "A-1", "amount": 2**70})
    decision = engine.evaluate(call, _state([], []), BASE)
    assert decision.decision == "block"
    assert any(v.error for v in decision.violations)
