"""How MemoryStore is built. Behavior every store shares is in test_store_contract.py."""

from typing import Any

from veto.engine import Decision, RunState, Violation
from veto.state import CheckInput, Decided
from veto.state.memory import MemoryStore

VERSION = "sha256:000000000000"


def _decided(decision: str = "allow") -> Decided:
    violations = [Violation("p1", "block", "nope", False)] if decision != "allow" else []
    return Decided(Decision(decision, violations, VERSION), latency_us=7)


def _allow(_: RunState) -> Decided:
    return _decided("allow")


def _inp(args: dict[str, Any] | None = None) -> CheckInput:
    return CheckInput("r1", "agent", "lookup", args if args is not None else {}, None)


async def test_get_run_returns_copies() -> None:
    store = MemoryStore()
    args: dict[str, Any] = {"nested": {"k": 1}}
    rec, _ = await store.check(_inp(args=args), lambda _s: _decided("block"))
    args["nested"]["k"] = 99

    view = await store.get_run("r1")
    view.calls[0].args["nested"]["k"] = 2
    view.calls[0].violations.append(Violation("x", "block", "x", False))
    view.calls[0].result["leak"] = True
    view.calls.clear()

    again = await store.get_run("r1")
    assert len(again.calls) == 1
    assert again.calls[0].args == {"nested": {"k": 1}}
    assert len(again.calls[0].violations) == 1
    assert again.calls[0].result == {}
    assert again.calls[0].call_id == rec.call_id


async def test_ping_and_close_are_noops() -> None:
    store = MemoryStore()
    await store.ping()
    await store.close()


async def test_check_does_not_copy_history_per_call() -> None:
    """Checks must stay cheap as a run grows: no deep copy of every stored record."""
    import copy
    from unittest import mock

    store = MemoryStore()
    for i in range(50):
        await store.check(_inp(args={"i": i, "blob": list(range(20))}), _allow)
    with mock.patch.object(copy, "deepcopy", wraps=copy.deepcopy) as spy:
        await store.check(_inp(args={"i": 999}), _allow)
    # A fixed handful for the new record (args, context, the returned copy), never one per
    # stored record: 50 records are already stored.
    assert spy.call_count <= 6
