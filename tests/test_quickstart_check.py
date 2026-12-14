"""The quickstart page and the script CI runs read one file, so the page cannot drift from what
is proven. These tests cover the file's shape and the script's runner (no network, no install)."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "ui" / "src" / "data" / "quickstart.json"
RUNS = {"bash", "background", "python", "expect", "file"}


def _script():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location(
        "check_quickstart", ROOT / "scripts/check_quickstart.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["check_quickstart"] = mod
    spec.loader.exec_module(mod)
    return mod


def _blocks() -> list[dict[str, str]]:
    steps = json.loads(DATA.read_text())["steps"]
    return [b for s in steps for b in s["blocks"]]


def test_every_step_is_complete_and_every_block_says_how_it_is_run() -> None:
    steps = json.loads(DATA.read_text())["steps"]
    assert steps
    ids = [s["id"] for s in steps]
    assert len(ids) == len(set(ids))
    for s in steps:
        assert {"id", "title", "text", "blocks"} <= set(s), s["id"]
        for b in s["blocks"]:
            assert {"label", "code", "run"} <= set(b), (s["id"], b.get("label"))
            assert b["run"] in RUNS, (s["id"], b["label"], b["run"])
            assert b["code"].strip()


def test_expected_output_always_follows_a_python_block() -> None:
    blocks = _blocks()
    for i, b in enumerate(blocks):
        if b["run"] == "expect":
            assert i > 0 and blocks[i - 1]["run"] == "python", b["label"]


def test_files_are_written_inside_the_working_folder() -> None:
    for b in _blocks():
        if b["run"] == "file":
            p = Path(b["label"])
            assert not p.is_absolute() and ".." not in p.parts, b["label"]


def test_runner_runs_bash_files_python_and_checks_the_output(tmp_path: Path) -> None:
    mod = _script()
    blocks = [
        {"label": "Terminal", "run": "bash", "code": "echo hi > made.txt"},
        {"label": "sub/note.txt", "run": "file", "code": "from a file"},
        {"label": "Python", "run": "python", "code": "print(open('sub/note.txt').read(), end='')"},
        {"label": "What it prints", "run": "expect", "code": "from a file"},
    ]
    mod.run_blocks(blocks, mod.Context(cwd=tmp_path, env={}, port=1, python=sys.executable))
    assert (tmp_path / "made.txt").read_text() == "hi\n"


def test_a_failing_command_stops_the_run_and_says_which(tmp_path: Path) -> None:
    mod = _script()
    blocks = [
        {"label": "Terminal", "run": "bash", "code": "exit 3"},
        {"label": "Terminal", "run": "bash", "code": "echo not reached > later.txt"},
    ]
    with pytest.raises(mod.QuickstartError, match="exit 3"):
        mod.run_blocks(blocks, mod.Context(cwd=tmp_path, env={}, port=1, python=sys.executable))
    assert not (tmp_path / "later.txt").exists()


def test_output_that_differs_from_the_page_is_an_error(tmp_path: Path) -> None:
    mod = _script()
    blocks = [
        {"label": "Python", "run": "python", "code": "print('real')"},
        {"label": "What it prints", "run": "expect", "code": "what the page says"},
    ]
    with pytest.raises(mod.QuickstartError, match="what the page says"):
        mod.run_blocks(blocks, mod.Context(cwd=tmp_path, env={}, port=1, python=sys.executable))


def test_the_port_is_substituted_so_the_page_can_show_the_default(tmp_path: Path) -> None:
    mod = _script()
    blocks = [
        {"label": "Python", "run": "python", "code": "print('http://127.0.0.1:8080')"},
        {"label": "What it prints", "run": "expect", "code": "http://127.0.0.1:8080"},
    ]
    # The page shows 8080; the script runs on its own port and still compares against the page.
    mod.run_blocks(blocks, mod.Context(cwd=tmp_path, env={}, port=8191, python=sys.executable))
