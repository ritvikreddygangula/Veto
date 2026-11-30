"""Loading and validating trace files (spec section 14)."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from veto.replay.traces import TraceError, load_traces

SPEC = [
    {
        "run_id": "r1",
        "step": 1,
        "tool": "lookup_order",
        "args": {"order_id": "A-1001"},
        "result": {"order_id": "A-1001", "total": 42.5},
        "expect": "allow",
    },
    {
        "run_id": "r1",
        "step": 2,
        "tool": "issue_refund",
        "args": {"order_id": "A-1001", "amount": 42.5},
        "result": {"refund_id": "R-1"},
        "expect": "allow",
    },
    {
        "run_id": "r2",
        "step": 1,
        "tool": "issue_refund",
        "args": {"order_id": "A-2002", "amount": 20.0},
        "expect": "block",
        "expect_policies": ["refund-requires-order-lookup"],
    },
]


def write(path: Path, rows: list[dict[str, object]], eol: str = "\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(eol.join(json.dumps(r) for r in rows) + eol)
    return path


def base(**over: object) -> dict[str, object]:
    row: dict[str, object] = {"run_id": "r", "step": 1, "tool": "t", "expect": "allow"}
    row.update(over)
    return row


def test_loads_spec_example(tmp_path: Path) -> None:
    lines = load_traces(write(tmp_path / "a.jsonl", SPEC))
    assert [(t.run_id, t.step, t.tool, t.expect) for t in lines] == [
        ("r1", 1, "lookup_order", "allow"),
        ("r1", 2, "issue_refund", "allow"),
        ("r2", 1, "issue_refund", "block"),
    ]
    assert lines[2].expect_policies == ("refund-requires-order-lookup",)
    assert lines[1].result == {"refund_id": "R-1"}
    assert lines[0].line == 1 and lines[2].line == 3
    assert lines[0].file == str(tmp_path / "a.jsonl")


def test_defaults(tmp_path: Path) -> None:
    (t,) = load_traces(write(tmp_path / "a.jsonl", [base()]))
    assert t.args == {} and t.result == {} and t.note == ""
    assert t.expect_policies is None and t.at is None


def test_parses_at_with_offset(tmp_path: Path) -> None:
    (t,) = load_traces(write(tmp_path / "a.jsonl", [base(at="2026-03-01T10:00:00+02:00")]))
    assert t.at == datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
    (z,) = load_traces(write(tmp_path / "b.jsonl", [base(at="2026-03-01T10:00:00Z")]))
    assert z.at == datetime(2026, 3, 1, 10, 0, tzinfo=UTC)


def test_rejects_unknown_field(tmp_path: Path) -> None:
    with pytest.raises(TraceError, match=r"a\.jsonl:1: .*bogus"):
        load_traces(write(tmp_path / "a.jsonl", [base(bogus=1)]))


@pytest.mark.parametrize("bad", ["deny", "ALLOW", None, 1])
def test_rejects_bad_expect(tmp_path: Path, bad: object) -> None:
    with pytest.raises(TraceError, match="expect"):
        load_traces(write(tmp_path / "a.jsonl", [base(expect=bad)]))


@pytest.mark.parametrize("bad", ["2026-01-01T00:00:00", "2026-01-01", "nope", 5])
def test_rejects_naive_or_bad_at(tmp_path: Path, bad: object) -> None:
    with pytest.raises(TraceError, match="at"):
        load_traces(write(tmp_path / "a.jsonl", [base(at=bad)]))


@pytest.mark.parametrize("bad", [0, -1, True, 1.0, "1"])
def test_rejects_step_zero_and_bool_step(tmp_path: Path, bad: object) -> None:
    with pytest.raises(TraceError, match="step"):
        load_traces(write(tmp_path / "a.jsonl", [base(step=bad)]))


@pytest.mark.parametrize(
    "row",
    [
        {"step": 1, "tool": "t", "expect": "allow"},
        base(run_id=1),
        base(tool=None),
        base(args=[]),
        base(result="x"),
        base(note=3),
        base(expect_policies="a"),
        base(expect_policies=[1]),
    ],
)
def test_rejects_wrong_types_and_missing(tmp_path: Path, row: dict[str, object]) -> None:
    with pytest.raises(TraceError, match=r"a\.jsonl:1"):
        load_traces(write(tmp_path / "a.jsonl", [row]))


def test_rejects_non_object_line(tmp_path: Path) -> None:
    p = tmp_path / "a.jsonl"
    p.write_text("[1]\n")
    with pytest.raises(TraceError, match=r"a\.jsonl:1"):
        load_traces(p)


def test_invalid_json_line_names_line(tmp_path: Path) -> None:
    p = tmp_path / "a.jsonl"
    p.write_text(json.dumps(base()) + "\n{not json\n")
    with pytest.raises(TraceError) as exc:
        load_traces(p)
    assert str(exc.value).startswith(f"{p}:2: ")
    assert exc.value.line == 2


def test_blank_lines_and_crlf_ignored(tmp_path: Path) -> None:
    p = tmp_path / "a.jsonl"
    rows = [base(step=1), base(step=2)]
    p.write_bytes(
        ("\r\n" + json.dumps(rows[0]) + "\r\n\r\n   \r\n" + json.dumps(rows[1]) + "\r\n").encode()
    )
    lines = load_traces(p)
    assert [t.step for t in lines] == [1, 2]
    assert [t.line for t in lines] == [2, 5]


def test_directory_is_recursive_and_sorted(tmp_path: Path) -> None:
    write(tmp_path / "b.jsonl", [base(run_id="b")])
    write(tmp_path / "sub" / "a.jsonl", [base(run_id="sub-a")])
    write(tmp_path / "a.jsonl", [base(run_id="a")])
    (tmp_path / "ignore.txt").write_text("x")
    assert [t.run_id for t in load_traces(tmp_path)] == ["a", "b", "sub-a"]


def test_no_jsonl_files_is_error(tmp_path: Path) -> None:
    (tmp_path / "x.txt").write_text("x")
    with pytest.raises(TraceError, match=r"no \.jsonl files"):
        load_traces(tmp_path)


def test_missing_path_is_error(tmp_path: Path) -> None:
    with pytest.raises(TraceError, match="nope"):
        load_traces(tmp_path / "nope")


def test_duplicate_step_is_error(tmp_path: Path) -> None:
    p = write(tmp_path / "a.jsonl", [base(step=1), base(step=2), base(step=1)])
    with pytest.raises(TraceError, match=r"a\.jsonl:3: .*duplicate step 1") as exc:
        load_traces(p)
    assert exc.value.line == 3


def test_same_run_id_in_two_files_is_not_a_duplicate(tmp_path: Path) -> None:
    write(tmp_path / "a.jsonl", [base()])
    write(tmp_path / "b.jsonl", [base()])
    assert len(load_traces(tmp_path)) == 2


def test_unicode_line_separator_inside_string_is_not_a_line_break(tmp_path: Path) -> None:
    p = tmp_path / "a.jsonl"
    note = "a" + chr(0x2028) + "b"
    p.write_text(json.dumps(base(note=note), ensure_ascii=False) + "\n", encoding="utf-8")
    (t,) = load_traces(p)
    assert t.note == note


def test_invalid_utf8_is_error(tmp_path: Path) -> None:
    p = tmp_path / "a.jsonl"
    p.write_bytes(b"\xff\xfe\n")
    with pytest.raises(TraceError, match=r"a\.jsonl"):
        load_traces(p)
