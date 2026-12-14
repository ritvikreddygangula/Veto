"""Searching calls newest first with filters and a cursor, on every store."""

from typing import Any

from veto.engine import Decision, RunState
from veto.state import CheckInput, Decided


def _decided(decision: str = "allow") -> Any:
    def decide(_: RunState) -> Decided:
        return Decided(Decision(decision, [], "v"), 1)

    return decide


async def _put(store: Any, run: str, tool: str, decision: str = "allow") -> str:
    rec, _ = await store.check(CheckInput(run, "agent", tool, {}, None), _decided(decision))
    return str(rec.call_id)


async def test_search_orders_newest_first(make_store: Any) -> None:
    store = await make_store()
    ids = [await _put(store, "r1", "t") for _ in range(3)]
    found = await store.search_calls()
    assert [r.call_id for r in found] == list(reversed(ids))


async def test_search_filters_each_field(make_store: Any) -> None:
    store = await make_store()
    a = await _put(store, "r1", "lookup", "allow")
    b = await _put(store, "r1", "refund", "block")
    c = await _put(store, "r2", "refund", "require_approval")
    assert [r.call_id for r in await store.search_calls(tool="refund")] == [c, b]
    assert [r.call_id for r in await store.search_calls(decision="block")] == [b]
    assert [r.call_id for r in await store.search_calls(run_id="r1")] == [b, a]
    assert [r.call_id for r in await store.search_calls(status="pending_approval")] == [c]


async def test_search_before_cursor_pages_without_gaps_or_repeats(make_store: Any) -> None:
    store = await make_store(
        clock=lambda: __import__("datetime").datetime(2026, 1, 1, tzinfo=__import__("datetime").UTC)
    )
    ids = [await _put(store, "r1", "t") for _ in range(5)]  # all in the same instant
    seen: list[str] = []
    cursor = None
    while True:
        page = await store.search_calls(before=cursor, limit=2)
        if not page:
            break
        seen += [r.call_id for r in page]
        cursor = page[-1].call_id
    assert seen == list(reversed(ids))


async def test_search_limit_is_applied(make_store: Any) -> None:
    store = await make_store()
    for _ in range(4):
        await _put(store, "r1", "t")
    assert len(await store.search_calls(limit=3)) == 3
