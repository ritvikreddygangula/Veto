"""A violation's `fix` is stored with the call in both stores; older records without it load."""

from typing import Any

from veto.engine import Decision, RunState, Violation
from veto.state import CheckInput, Decided

FIX = {"tool": "lookup_order", "hint": "Look up this order first."}


def _inp() -> CheckInput:
    return CheckInput("r1", "agent", "issue_refund", {}, None)


async def test_fix_round_trips(make_store: Any) -> None:
    store = await make_store()
    with_fix = Violation("needs-lookup", "block", "Look first.", False, FIX)
    plain = Violation("plain", "block", "Plain.", False)

    def decide(_: RunState) -> Decided:
        return Decided(Decision("block", [with_fix, plain], "v"), 1)

    rec, _ = await store.check(_inp(), decide)
    again = await store.get_call(rec.call_id)
    assert [(v.policy_id, v.fix) for v in again.violations] == [
        ("needs-lookup", FIX),
        ("plain", None),
    ]
