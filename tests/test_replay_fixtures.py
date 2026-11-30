"""The committed traces pass, and the deliberately wrong fixture fails readably."""

import pytest

from veto.cli import main


def test_handwritten_traces_pass(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["test", "--policies", "policies", "--traces", "testdata/traces"]) == 0
    out = capsys.readouterr().out
    assert "mismatches: 0" in out


def test_failing_fixture_exits_1_with_readable_diff(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["test", "--policies", "policies", "--traces", "testdata/fixtures/failing.jsonl"])
    assert code == 1
    out = capsys.readouterr().out
    assert "MISMATCH" in out
    assert "run=wrong-label" in out
    assert "expected=allow got=block" in out
    assert "refund-requires-order-lookup" in out
