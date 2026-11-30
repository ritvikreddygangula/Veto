"""The veto test command: exit codes and output (spec section 13)."""

import json
from pathlib import Path

import pytest

from veto.cli import main

POLICIES = "policies"


def write(path: Path, rows: list[dict[str, object]]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def row(n: int, tool: str, expect: str, **extra: object) -> dict[str, object]:
    return {"run_id": "r", "step": n, "tool": tool, "expect": expect, **extra}


MATCHING = [
    row(1, "lookup_order", "allow", args={"order_id": "A-1"}),
    row(2, "issue_refund", "allow", args={"order_id": "A-1", "amount": 20.0}),
]
# One true positive (block), so precision and recall are both 1.0.
WITH_BLOCK = [
    *MATCHING,
    {
        "run_id": "q",
        "step": 1,
        "tool": "issue_refund",
        "args": {"order_id": "A-2", "amount": 20.0},
        "expect": "block",
    },
]
# Nothing intercepted, nothing expected to be: precision and recall are null.
ALLOW_ONLY = [row(1, "lookup_order", "allow", args={"order_id": "A-1"})]
# A wrong label: the refund has no lookup so Veto blocks it.
WRONG = [row(1, "issue_refund", "allow", args={"order_id": "A-1", "amount": 20.0})]


def run_cli(
    capsys: pytest.CaptureFixture[str], traces: Path, *extra: str, policies: str = POLICIES
) -> tuple[int, str, str]:
    code = main(["test", "--policies", policies, "--traces", str(traces), *extra])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_all_match_exits_0(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run_cli(capsys, write(tmp_path / "a.jsonl", MATCHING))
    assert code == 0
    assert "MISMATCH" not in out
    assert "total: 2" in out and "mismatches: 0" in out
    assert err == ""


def test_mismatch_exits_1_and_prints_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    p = write(tmp_path / "a.jsonl", WRONG)
    code, out, _ = run_cli(capsys, p)
    assert code == 1
    assert (
        f"MISMATCH {p}:1 run=r step=1 tool=issue_refund expected=allow got=block "
        "policies=refund-requires-order-lookup missing=-"
    ) in out


def test_json_flag_prints_one_object(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run_cli(capsys, write(tmp_path / "a.jsonl", WRONG), "--json")
    assert code == 1
    data = json.loads(out)
    assert data["summary"]["mismatches"] == 1
    assert data["mismatches"][0]["got"] == "block"


def test_bad_trace_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = tmp_path / "a.jsonl"
    p.write_text("{nope\n")
    code, out, err = run_cli(capsys, p)
    assert code == 2
    assert out == ""
    assert f"{p}:1" in err and err.startswith("veto test:")


def test_no_trace_files_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run_cli(capsys, tmp_path)
    assert code == 2 and ".jsonl" in err


def test_bad_policies_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "p.yaml").write_text("version: 1\npolicies: nope\n")
    code, out, err = run_cli(capsys, write(tmp_path / "a.jsonl", MATCHING), policies=str(bad))
    assert code == 2
    assert out == "" and err.startswith("veto test:")


def test_min_precision_not_met_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Expected allow, got block: precision is 0/1.
    p = write(tmp_path / "a.jsonl", WRONG)
    code, _, err = run_cli(capsys, p, "--min-precision", "0.5")
    assert code == 1
    assert "precision" in err


def test_null_metric_fails_positive_threshold(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    p = write(tmp_path / "a.jsonl", ALLOW_ONLY)
    code, out, err = run_cli(capsys, p, "--min-precision", "0.5")
    assert code == 1
    assert "precision: null" in out
    assert "null" in err
    assert run_cli(capsys, p, "--min-recall", "0.5")[0] == 1
    assert run_cli(capsys, p, "--min-precision", "0.0")[0] == 0
    assert run_cli(capsys, p)[0] == 0


def test_min_recall_met_exits_0(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = write(tmp_path / "a.jsonl", WITH_BLOCK)
    code, _, _ = run_cli(capsys, p, "--min-recall", "1.0", "--min-precision", "1.0")
    assert code == 0


def test_min_recall_not_met_exits_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Expected block but allowed: a miss.
    p = write(tmp_path / "a.jsonl", [row(1, "lookup_order", "block", args={"order_id": "A-1"})])
    code, _, err = run_cli(capsys, p, "--min-recall", "0.5")
    assert code == 1 and "recall" in err


@pytest.mark.parametrize("bad", ["nan", "-0.1", "1.5", "abc", "inf"])
def test_bad_threshold_exits_2(
    bad: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    p = write(tmp_path / "a.jsonl", MATCHING)
    with pytest.raises(SystemExit) as exc:
        run_cli(capsys, p, "--min-precision", bad)
    assert exc.value.code == 2


def test_flags_read_env_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("VETO_POLICIES", POLICIES)
    p = write(tmp_path / "a.jsonl", MATCHING)
    assert main(["test", "--traces", str(p)]) == 0
    monkeypatch.setenv("VETO_POLICIES", str(tmp_path / "missing"))
    assert main(["test", "--traces", str(p)]) == 2
    capsys.readouterr()
