"""Trace files found in review that crashed, or were judged differently from the server.

Each must be a TraceError naming the file and line, so `veto test` exits 2, never 1.
"""

from pathlib import Path

import pytest

from veto.replay.traces import TraceError, load_traces

GOOD = '"run_id": "r", "tool": "lookup_order", "expect": "allow"'

HOSTILE = {
    "huge_step": '{"run_id": "r", "step": 1000000000000, "tool": "t", "expect": "allow"}',
    "c_int_step": '{"run_id": "r", "step": 99999999999999999999, "tool": "t", "expect": "allow"}',
    "deep_args": '{"step": 1, ' + GOOD + ', "args": {"x": ' + "[" * 100000 + "]" * 100000 + "}}",
    "nested_65": '{"step": 1, ' + GOOD + ', "args": {"x": ' + "[" * 70 + "]" * 70 + "}}",
    "duplicate_key": (
        '{"step": 1, "run_id": "r", "tool": "t", "tool": "issue_refund", "expect": "allow"}'
    ),
    "int_over_uint64": '{"step": 1, ' + GOOD + ', "args": {"x": 18446744073709551616}}',
    "overflow_float": '{"step": 1, ' + GOOD + ', "args": {"x": 1e400}}',
    "lone_surrogate": '{"step": 1, ' + GOOD + ', "args": {"x": "\\ud800"}}',
    "nul": '{"step": 1, ' + GOOD + ', "result": {"x": "a\\u0000b"}}',
    "empty_run_id": '{"step": 1, "run_id": "", "tool": "t", "expect": "allow"}',
    "bad_tool_chars": '{"step": 1, "run_id": "r", "tool": "issue refund", "expect": "allow"}',
    "at_out_of_range": '{"step": 1, ' + GOOD + ', "at": "9999-12-31T23:00:00-05:00"}',
}


@pytest.mark.parametrize("line", HOSTILE.values(), ids=HOSTILE.keys())
def test_hostile_line_is_trace_error(tmp_path: Path, line: str) -> None:
    path = tmp_path / "t.jsonl"
    path.write_text(line + "\n")
    with pytest.raises(TraceError) as info:
        load_traces(path)
    assert info.value.file == str(path)
    assert info.value.line == 1


def test_line_over_1mib_is_trace_error(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    path.write_text('{"step": 1, ' + GOOD + ', "note": "' + "x" * 1_100_000 + '"}\n')
    with pytest.raises(TraceError, match="1048576 bytes"):
        load_traces(path)


@pytest.mark.parametrize("content", ["", "\n\n", "   \n"], ids=["empty", "newlines", "spaces"])
def test_no_trace_lines_is_error(tmp_path: Path, content: str) -> None:
    """Otherwise the CI gate would pass while checking nothing."""
    (tmp_path / "a.jsonl").write_text(content)
    with pytest.raises(TraceError, match="no trace lines found"):
        load_traces(tmp_path)
