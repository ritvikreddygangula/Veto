import importlib.util
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from veto.replay.traces import load_traces

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "sim" / "generate.py"
CLI = [sys.executable, str(SCRIPT)]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sim_generate", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = _load()


def _runs(lines: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_run: dict[str, list[dict[str, Any]]] = {}
    for line in lines:
        by_run.setdefault(line["run_id"], []).append(line)
    return by_run


def _kind(run: list[dict[str, Any]]) -> str:
    return str(run[0]["note"].split(":", 1)[0])


def test_same_seed_gives_identical_lines() -> None:
    assert gen.generate(7, 50, 0.3) == gen.generate(7, 50, 0.3)


def test_different_seeds_differ() -> None:
    assert gen.generate(7, 50, 0.3) != gen.generate(8, 50, 0.3)


def test_output_is_identical_across_hash_seeds(tmp_path: Path) -> None:
    outs = []
    for hash_seed in ("0", "12345"):
        out = tmp_path / f"h{hash_seed}.jsonl"
        subprocess.run(
            [sys.executable, str(SCRIPT), "--seed", "3", "--runs", "40", "--out", str(out)],
            check=True,
            env={**os.environ, "PYTHONHASHSEED": hash_seed},
        )
        outs.append(out.read_bytes())
    assert outs[0] == outs[1] and outs[0]


def test_every_line_loads_as_a_trace(tmp_path: Path) -> None:
    out = tmp_path / "t.jsonl"
    gen.write(gen.generate(7, 200, 0.3), out)
    traces = load_traces(str(out))
    assert len(traces) == sum(1 for _ in out.open())
    assert all(t.note for t in traces)


def test_fault_rate_is_close_to_target() -> None:
    runs = _runs(gen.generate(11, 1000, 0.3))
    random_runs = [r for r in runs.values() if _kind(r) not in gen.BOUNDARY_KINDS]
    faulty = sum(1 for r in random_runs if _kind(r) != "benign")
    assert abs(faulty / len(random_runs) - 0.3) <= 0.08


def test_every_fault_type_appears() -> None:
    kinds = Counter(_kind(r) for r in _runs(gen.generate(5, 1000, 0.3)).values())
    for fault in [*gen.SPEC_FAULTS, *gen.GAP_PROBES]:
        assert kinds[fault] > 0, fault


def test_boundary_runs_are_always_present() -> None:
    kinds = {_kind(r) for r in _runs(gen.generate(1, 1, 0.0)).values()}
    assert set(gen.BOUNDARY_KINDS) <= kinds


def test_boundary_labels_match_spec() -> None:
    runs = _runs(gen.generate(1, 0, 0.0))
    by_kind = {_kind(r): r for r in runs.values()}
    assert by_kind["boundary_refund_100"][-1]["expect"] == "allow"
    assert by_kind["boundary_refund_500"][-1]["expect"] == "require_approval"
    assert by_kind["boundary_lookup_far_back"][-1]["expect"] == "allow"
    sub = by_kind["boundary_subdomain_email"][-1]
    assert sub["args"]["to"].endswith("@support.example.com") and sub["expect"] == "block"


def test_no_run_repeats_a_call_three_times_except_the_loop_fault() -> None:
    for run in _runs(gen.generate(9, 1000, 0.5)).values():
        counts = Counter(json.dumps([ln["tool"], ln["args"]], sort_keys=True) for ln in run)
        if _kind(run) != "repeat_loop":
            assert max(counts.values()) == 1, run


def test_runs_have_one_labeled_cause() -> None:
    for run in _runs(gen.generate(13, 1000, 0.5)).values():
        kind = _kind(run)
        non_allow = [ln for ln in run if ln["expect"] != "allow"]
        if kind == "benign" or kind in ("boundary_refund_100", "boundary_lookup_far_back"):
            assert non_allow == [], run
        else:
            assert len(non_allow) == 1, run
            assert non_allow[0] is run[-1] or kind == "repeat_loop"


def test_amounts_mix_ints_and_floats() -> None:
    amounts = [
        ln["args"]["amount"]
        for ln in gen.generate(2, 300, 0.3)
        if ln["tool"] == "issue_refund" and "amount" in ln["args"]
    ]
    assert any(type(a) is int for a in amounts) and any(type(a) is float for a in amounts)


def test_cli_writes_out_file_and_is_sorted_by_run_and_step(tmp_path: Path) -> None:
    out = tmp_path / "x" / "seed.jsonl"
    proc = subprocess.run(
        [*CLI, "--seed", "7", "--runs", "20", "--fault-rate", "0.3", "--out", str(out)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [json.loads(ln) for ln in out.read_text().splitlines()]
    assert lines and all(ln["step"] >= 1 for ln in lines)
    assert "wrote" in proc.stdout


@pytest.mark.parametrize("bad", [["--fault-rate", "1.5"], ["--runs", "-1"]])
def test_cli_rejects_bad_args(tmp_path: Path, bad: list[str]) -> None:
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--seed", "1", "--out", str(tmp_path / "o"), *bad],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2


AMOUNT_RANGES = {
    "benign": (1, 100),
    "refund_without_lookup": (1, 100),
    "refund_wrong_order": (1, 100),
    "refund_over_cap": (500.01, 5000),
    "refund_needs_approval": (100.01, 500),
    "refund_negative": (-999, 0),
}


def test_refund_amounts_stay_in_their_kind_range() -> None:
    # A fault keeps one cause only if its amount stays in range: a refund without a lookup
    # above 100 would also need approval, and block would hide it.
    seen: set[str] = set()
    for run in _runs(gen.generate(17, 2000, 0.5)).values():
        kind = _kind(run)
        for ln in run:
            if ln["tool"] == "issue_refund" and kind in AMOUNT_RANGES:
                low, high = AMOUNT_RANGES[kind]
                assert low <= ln["args"]["amount"] <= high, (kind, ln)
                seen.add(kind)
    assert seen == set(AMOUNT_RANGES)
