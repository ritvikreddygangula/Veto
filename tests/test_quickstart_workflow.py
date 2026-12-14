"""The workflow that proves the quickstart: wheels on every change, PyPI on demand."""

from pathlib import Path
from typing import Any

import yaml

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "quickstart.yml"


def _doc() -> dict[Any, Any]:
    return yaml.safe_load(WORKFLOW.read_text())  # type: ignore[no-any-return]


def test_runs_on_changes_to_the_page_the_script_and_the_packages() -> None:
    on = _doc()[True]  # YAML reads the key `on` as True
    for event in ("push", "pull_request"):
        paths = on[event]["paths"]
        assert "ui/src/data/quickstart.json" in paths
        assert "scripts/check_quickstart.py" in paths
        assert "src/**" in paths and "sdk/python/**" in paths


def test_can_be_run_by_hand_against_pypi_or_wheels() -> None:
    source = _doc()[True]["workflow_dispatch"]["inputs"]["source"]
    assert source["options"] == ["wheels", "pypi"] and source["default"] == "wheels"


def test_each_source_runs_the_real_script() -> None:
    steps = _doc()["jobs"]["quickstart"]["steps"]
    runs = [s["run"] for s in steps if "run" in s]
    assert any("check_quickstart.py --wheels dist" in r for r in runs)
    assert any("check_quickstart.py --pypi" in r for r in runs)
    assert _doc()["permissions"].get("contents") != "write"
