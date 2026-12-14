"""Finding one user's recent calls by the trusted context.user_id, on every store."""

from datetime import UTC, datetime, timedelta
from typing import Any

from veto.engine import Decision, RunState
from veto.state import CheckInput, Decided


def _allow(_: RunState) -> Decided:
    return Decided(Decision("allow", [], "v"), 1)


async def _put(store: Any, user: Any, run: str = "r1", tool: str = "refund") -> str:
    ctx = {} if user is None else {"user_id": user}
    inp = CheckInput(run, "agent", tool, {"amount": 5}, None, context=ctx)
    rec, _ = await store.check(inp, _allow)
    return str(rec.call_id)


EPOCH = datetime(2026, 1, 1, tzinfo=UTC)


async def test_matches_user_id_exactly(make_store: Any) -> None:
    store = await make_store()
    mine = await _put(store, "u1")
    await _put(store, "u10")
    await _put(store, "U1")
    await _put(store, "u1 ")
    found = await store.calls_for_user("u1", EPOCH)
    assert [r.call_id for r in found] == [mine]


async def test_excludes_the_given_call(make_store: Any) -> None:
    store = await make_store()
    a = await _put(store, "u1")
    b = await _put(store, "u1")
    found = await store.calls_for_user("u1", EPOCH, exclude_call_id=b)
    assert [r.call_id for r in found] == [a]


async def test_ignores_other_users_and_older_calls(make_store: Any) -> None:
    store = await make_store()
    old = await _put(store, "u1")
    await _put(store, "u2")
    await _put(store, None)
    future = datetime.now(UTC) + timedelta(days=1)
    assert await store.calls_for_user("u1", future) == []
    assert [r.call_id for r in await store.calls_for_user("u1", EPOCH)] == [old]


async def test_non_string_user_id_never_matches(make_store: Any) -> None:
    store = await make_store()
    await _put(store, 1)
    await _put(store, {"id": "1"})
    await _put(store, ["u1"])
    assert await store.calls_for_user("1", EPOCH) == []
    assert await store.calls_for_user("u1", EPOCH) == []


async def test_newest_first_and_limited(make_store: Any) -> None:
    store = await make_store()
    ids = [await _put(store, "u1") for _ in range(4)]
    found = await store.calls_for_user("u1", EPOCH, limit=3)
    assert [r.call_id for r in found] == list(reversed(ids))[:3]
