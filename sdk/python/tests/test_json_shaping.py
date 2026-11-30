import datetime as dt
import inspect
import math
from decimal import Decimal
from typing import Any

import pytest

from veto_guard import VetoRequestError
from veto_guard._json import encode_args, shape_result


def _encode(fn: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
    return encode_args(inspect.signature(fn), args, kwargs)


def test_encode_args_binds_names_and_applies_defaults() -> None:
    def f(order_id: str, amount: float = 10.0) -> None: ...

    assert _encode(f, "A-1") == {"order_id": "A-1", "amount": 10.0}
    assert _encode(f, amount=3, order_id="B") == {"order_id": "B", "amount": 3}


def test_encode_args_flattens_kwargs_and_lists_varargs() -> None:
    def f(a: int, *rest: int, **kw: Any) -> None: ...

    assert _encode(f, 1, 2, 3, amount=5, to="x@y") == {
        "a": 1,
        "rest": [2, 3],
        "amount": 5,
        "to": "x@y",
    }
    assert _encode(f, 1) == {"a": 1, "rest": []}


def test_encode_args_stringifies_odd_types() -> None:
    def f(when: Any, price: Any, tags: Any, blob: Any) -> None: ...

    out = _encode(f, dt.datetime(2026, 1, 2, 3, 4), Decimal("1.50"), {"x"}, b"hi")
    assert out == {"when": "2026-01-02 03:04:00", "price": "1.50", "tags": "{'x'}", "blob": "b'hi'"}


def test_encode_args_wrong_call_raises_type_error_like_python() -> None:
    def f(a: int) -> None: ...

    with pytest.raises(TypeError):
        _encode(f, 1, 2)


@pytest.mark.parametrize("bad", [math.nan, math.inf, {(1, 2): "tuple key"}])
def test_encode_args_refuses_values_json_cannot_carry(bad: Any) -> None:
    def f(x: Any) -> None: ...

    with pytest.raises(VetoRequestError) as info:
        _encode(f, bad)
    assert (info.value.status, info.value.code) == (None, "invalid_args")


def test_encode_args_refuses_circular_values() -> None:
    def f(x: Any) -> None: ...

    loop: list[Any] = []
    loop.append(loop)
    with pytest.raises(VetoRequestError):
        _encode(f, loop)


def test_shape_result_dict_passes_through_normalized() -> None:
    assert shape_result({"refund_id": "R-1", "n": 2}) == {"refund_id": "R-1", "n": 2}
    assert shape_result({"at": dt.date(2026, 1, 2), 3: (1, 2)}) == {"at": "2026-01-02", "3": [1, 2]}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, {}),
        (5, {"value": 5}),
        ("ok", {"value": "ok"}),
        ([1, "a"], {"value": [1, "a"]}),
        (dt.datetime(2026, 1, 2), {"value": "2026-01-02 00:00:00"}),
        ({1, 2}, {"value": "{1, 2}"}),
        (b"raw", {"value": "b'raw'"}),
        (math.nan, {"value": "nan"}),
        ({(1, 2): "x"}, {"value": "{(1, 2): 'x'}"}),
    ],
)
def test_shape_result_degrades_to_value(value: Any, expected: dict[str, Any]) -> None:
    assert shape_result(value) == expected


def test_shape_result_circular_and_unprintable_values_never_raise() -> None:
    loop: list[Any] = []
    loop.append(loop)
    assert shape_result(loop) == {"value": "[[...]]"}

    class Hostile:
        def __str__(self) -> str:
            raise RuntimeError("no")

        def __repr__(self) -> str:
            raise RuntimeError("no")

    assert shape_result(Hostile()) == {"value": "<unprintable Hostile>"}


def _nested(depth: int) -> Any:
    value: Any = []
    for _ in range(depth - 1):
        value = [value]
    return value


SERVER_REFUSES = [
    "a\x00b",
    "\ud800",
    {"k\x00": 1},
    2**70,
    -(2**63) - 1,
    _nested(65),
    "x" * 1_100_000,
]


@pytest.mark.parametrize("bad", SERVER_REFUSES, ids=lambda v: repr(v)[:20])
def test_encode_args_refuses_what_the_server_would_refuse(bad: Any) -> None:
    def f(x: Any) -> None: ...

    with pytest.raises(VetoRequestError) as info:
        _encode(f, bad)
    assert info.value.code == "invalid_args"


def test_encode_args_accepts_the_server_limits_themselves() -> None:
    def f(x: Any, y: Any, z: Any) -> None: ...

    assert _encode(f, 2**64 - 1, -(2**63), _nested(63)) == {
        "x": 2**64 - 1,
        "y": -(2**63),
        "z": _nested(63),
    }


def test_kwarg_named_like_varargs_is_refused() -> None:
    def f(a: int, *items: int, **kw: Any) -> None: ...

    with pytest.raises(VetoRequestError, match="items"):
        _encode(f, 1, 2, 3, items="KW")


@pytest.mark.parametrize("bad", SERVER_REFUSES, ids=lambda v: repr(v)[:20])
def test_shape_result_degrades_what_the_server_would_refuse(bad: Any) -> None:
    shaped = shape_result(bad)
    assert set(shaped) == {"value"}
    text = shaped["value"]
    assert isinstance(text, str)
    assert "\x00" not in text and len(text) <= 4100
    text.encode("utf-8")  # no lone surrogates left


def test_shape_result_degrades_a_dict_the_server_would_refuse() -> None:
    shaped = shape_result({"note": "a\x00b"})
    assert shaped == {"value": "{'note': 'a\\x00b'}"}
