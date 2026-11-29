from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from veto.engine import Attempt, Call, Engine, HistoryEntry, RunState
from veto.policy import load_policies

T0 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
NOW = T0 + timedelta(minutes=5)


@pytest.fixture(scope="module")
def engine() -> Engine:
    return Engine.from_policy_set(load_policies("policies/starter.yaml"))


def lookup(order: str = "A-1", status: str = "succeeded") -> HistoryEntry:
    return HistoryEntry("c1", "lookup_order", {"order_id": order}, status, {}, T0)


def attempt(tool: str, args: dict[str, Any], decision: str = "allow") -> Attempt:
    return Attempt(tool, args, decision, T0)


def refund(**args: Any) -> Call:
    return Call("r", "agent", "issue_refund", args)


def email(**args: Any) -> Call:
    return Call("r", "agent", "send_email", args)


def lookup_call() -> Call:
    return Call("r", "agent", "lookup_order", {"order_id": "A-1"})


def run(
    history: list[HistoryEntry] | None = None, attempts: list[Attempt] | None = None
) -> RunState:
    return RunState("r", T0, history or [], attempts or [])


LOOKED_UP = [lookup()]
SAME = {"order_id": "A-1"}
OTHER = {"order_id": "A-2"}
CAP = "refund-amount-cap"
APPROVAL = "refund-large-needs-approval"
LOOKUP_REQ = "refund-requires-order-lookup"
ALLOWLIST = "email-recipient-allowlist"
LOOP = "repeat-call-loop"

CASES: list[Any] = [
    pytest.param(
        refund(order_id="A-1", amount=42.5), run(LOOKED_UP), "allow", [], id="lookup-then-refund"
    ),
    pytest.param(
        refund(order_id="A-1", amount=42.5), run(), "block", [LOOKUP_REQ], id="refund-no-lookup"
    ),
    pytest.param(
        refund(order_id="A-2", amount=42.5),
        run(LOOKED_UP),
        "block",
        [LOOKUP_REQ],
        id="lookup-other-order",
    ),
    pytest.param(
        refund(order_id="A-1", amount=42.5),
        run([lookup(status="failed")]),
        "block",
        [LOOKUP_REQ],
        id="lookup-failed",
    ),
    pytest.param(
        refund(order_id="A-1", amount=750.0),
        run(LOOKED_UP),
        "block",
        [CAP, APPROVAL],
        id="refund-750",
    ),
    pytest.param(
        refund(order_id="A-1", amount=250.0),
        run(LOOKED_UP),
        "require_approval",
        [APPROVAL],
        id="refund-250",
    ),
    pytest.param(
        refund(order_id="A-1", amount=100.0), run(LOOKED_UP), "allow", [], id="refund-exactly-100"
    ),
    pytest.param(
        refund(order_id="A-1", amount=500.0),
        run(LOOKED_UP),
        "require_approval",
        [APPROVAL],
        id="refund-exactly-500",
    ),
    pytest.param(refund(order_id="A-1"), run(LOOKED_UP), "block", [CAP], id="refund-no-amount"),
    pytest.param(email(to="jane@example.com"), run(), "allow", [], id="email-ok"),
    pytest.param(email(to="x@gmail.com"), run(), "block", [ALLOWLIST], id="email-gmail"),
    pytest.param(
        email(to="jane@support.example.com"), run(), "block", [ALLOWLIST], id="email-subdomain"
    ),
    pytest.param(email(), run(), "block", [ALLOWLIST], id="email-no-to"),
    pytest.param(
        lookup_call(),
        run(attempts=[attempt("lookup_order", SAME)] * 2),
        "block",
        [LOOP],
        id="repeat-two-identical",
    ),
    pytest.param(
        lookup_call(),
        run(attempts=[attempt("lookup_order", SAME)]),
        "allow",
        [],
        id="repeat-one-identical",
    ),
    pytest.param(
        lookup_call(),
        run(attempts=[attempt("lookup_order", OTHER)] * 2),
        "allow",
        [],
        id="repeat-different-args",
    ),
    pytest.param(
        lookup_call(),
        run(attempts=[attempt("lookup_order", SAME, "block")] * 2),
        "block",
        [LOOP],
        id="repeat-blocked-counts",
    ),
]


@pytest.mark.parametrize(("c", "st", "decision", "ids"), CASES)
def test_starter_policy_case(
    engine: Engine, c: Call, st: RunState, decision: str, ids: list[str]
) -> None:
    d = engine.evaluate(c, st, NOW)
    assert d.decision == decision
    assert [v.policy_id for v in d.violations] == ids
    assert not any(v.error for v in d.violations)


@pytest.mark.parametrize(("int_amount", "float_amount"), [(100, 100.0), (500, 500.0), (501, 501.0)])
def test_int_and_float_amounts_decide_the_same(
    engine: Engine, int_amount: int, float_amount: float
) -> None:
    a = engine.evaluate(refund(order_id="A-1", amount=int_amount), run(LOOKED_UP), NOW)
    b = engine.evaluate(refund(order_id="A-1", amount=float_amount), run(LOOKED_UP), NOW)
    assert a.decision == b.decision
    assert [v.policy_id for v in a.violations] == [v.policy_id for v in b.violations]
