import pytest

from veto.state.base import json_equal


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ({"a": 1, "b": 2}, {"b": 2, "a": 1}),
        (1, 1.0),
        ([1, {"x": None}], [1.0, {"x": None}]),
        ("s", "s"),
        (True, True),
    ],
)
def test_json_equal_true(a: object, b: object) -> None:
    assert json_equal(a, b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (1, True),
        (0, False),
        ({"a": 1}, {"a": True}),
        ([1, 2], [2, 1]),
        ({"a": 1}, {"a": 1, "b": 2}),
        ("1", 1),
        (None, 0),
        ([True], [1]),
    ],
)
def test_json_equal_false(a: object, b: object) -> None:
    assert not json_equal(a, b)
