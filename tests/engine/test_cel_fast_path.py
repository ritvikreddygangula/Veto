"""The fast conversion path must produce exactly what the original recursive conversion did.

`_reference_to_cel` is the conversion as it was before the fast path (D-019, benchmarks
branch). The engine's decisions depend on these values, so they must match for any input.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from google.protobuf.timestamp_pb2 import Timestamp
from hypothesis import given
from hypothesis import strategies as st

from veto.engine import cel
from veto.engine.cel import _INT_MIN, _UINT_MAX, _escape, _is_unicode_safe, _to_cel, _widen_int


def _reference_to_cel(value: Any, *, widen_ints: bool = False) -> Any:
    if widen_ints and isinstance(value, str) and not _is_unicode_safe(value):
        return _escape(value)
    if (
        widen_ints
        and isinstance(value, int)
        and not isinstance(value, bool)
        and not _INT_MIN <= value <= _UINT_MAX
    ):
        return _widen_int(value)
    if isinstance(value, datetime):
        ts = Timestamp()
        ts.FromDatetime(value.astimezone(UTC))
        return ts
    if isinstance(value, Mapping):
        return {
            _reference_to_cel(k, widen_ints=widen_ints): _reference_to_cel(v, widen_ints=widen_ints)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [_reference_to_cel(v, widen_ints=widen_ints) for v in value]
    return value


aware = st.datetimes(
    min_value=datetime(1970, 1, 2), max_value=datetime(2200, 1, 1), timezones=st.just(UTC)
) | st.builds(
    lambda d, h: d.replace(tzinfo=timezone(timedelta(hours=h))),
    st.datetimes(min_value=datetime(1970, 1, 2), max_value=datetime(2200, 1, 1)),
    st.integers(-12, 12),
)
scalars = (
    st.none()
    | st.booleans()
    | st.integers(min_value=-(2**70), max_value=2**70)
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(alphabet=st.characters(min_codepoint=0xD7F0, max_codepoint=0xE010) | st.characters())
    | st.text()
)
keys = st.text() | st.text(alphabet=st.characters(min_codepoint=0xD7F0, max_codepoint=0xE010))
values = st.recursive(
    scalars | aware,
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(keys, inner, max_size=4),
    max_leaves=25,
)
history_item = st.fixed_dictionaries(
    {
        "call_id": st.text(),
        "tool": st.text(),
        "args": st.dictionaries(keys, values, max_size=4),
        "status": st.sampled_from(["allowed", "succeeded", "failed"]),
        "result": st.dictionaries(keys, values, max_size=4),
        "at": aware,
    }
)


@given(values)
def test_fast_path_matches_reference_for_any_value(value: Any) -> None:
    assert _to_cel(value, widen_ints=True) == _reference_to_cel(value, widen_ints=True)
    assert _to_cel(value) == _reference_to_cel(value)


@given(st.lists(history_item, max_size=8))
def test_fast_path_matches_reference_for_histories(history: list[dict[str, Any]]) -> None:
    assert _to_cel(history, widen_ints=True) == _reference_to_cel(history, widen_ints=True)


def test_plain_json_is_passed_through_without_copying() -> None:
    args = {"order_id": "A-1", "amount": 42.5, "items": [{"sku": "S", "qty": 1}]}
    assert cel._to_cel(args, widen_ints=True) is args


def test_values_that_need_conversion_are_still_converted() -> None:
    at = datetime(2026, 1, 1, tzinfo=UTC)
    out = _to_cel({"a": [2**70, "\ud800", at]}, widen_ints=True)
    assert out == _reference_to_cel({"a": [2**70, "\ud800", at]}, widen_ints=True)
    assert isinstance(out["a"][2], Timestamp)
