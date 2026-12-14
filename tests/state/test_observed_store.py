"""What the rules said when observe mode let a call through is stored with the call."""

from typing import Any

from veto.engine import Decision, RunState, Violation
from veto.state import CheckInput, Decided

VIOLATION = Violation("never-drop", "block", "never drop a table", False)


def _inp(run_id: str = "r1") -> CheckInput:
    return CheckInput(run_id, "agent", "drop_table", {}, None)


async def test_observed_decision_round_trips(make_store: Any) -> None:
    store = await make_store()

    def observe(_: RunState) -> Decided:
        return Decided(Decision("allow", [VIOLATION], "v"), 1, observed="block")

    rec, _ = await store.check(_inp(), observe)
    assert rec.observed_decision == "block"
    assert rec.status == "allowed"
    again = await store.get_call(rec.call_id)
    assert again.observed_decision == "block"
    assert [v.policy_id for v in again.violations] == ["never-drop"]


async def test_a_normal_call_has_none(make_store: Any) -> None:
    store = await make_store()
    rec, _ = await store.check(_inp(), lambda _s: Decided(Decision("allow", [], "v"), 1))
    assert (await store.get_call(rec.call_id)).observed_decision is None
