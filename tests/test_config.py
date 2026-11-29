import pytest

from veto.config import parse_duration_ms


@pytest.mark.parametrize(
    ("text", "expected"),
    [("50ms", 50.0), ("0.5s", 500.0), ("2s", 2000.0), ("250us", 0.25), ("0ms", 0.0)],
)
def test_parse_duration_ms(text: str, expected: float) -> None:
    assert parse_duration_ms(text) == pytest.approx(expected)


@pytest.mark.parametrize("bad", ["", "50", "ms", "-5ms", "5 ms", "5m", "abc", "nanms", "infs"])
def test_parse_duration_ms_rejects(bad: str) -> None:
    with pytest.raises(ValueError, match="duration"):
        parse_duration_ms(bad)
