"""The product page may only be published from main, after its own tests pass."""

from pathlib import Path
from typing import Any

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "site.yml"


def _load() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(WORKFLOW.read_text())
    return data


def test_only_main_can_deploy_and_only_after_the_build() -> None:
    deploy = _load()["jobs"]["deploy"]
    assert deploy["if"] == "github.ref == 'refs/heads/main' && github.event_name != 'pull_request'"
    assert deploy["needs"] == "build"
    assert deploy["environment"]["name"] == "github-pages"


def test_only_the_deploy_job_can_write() -> None:
    wf = _load()
    assert wf["permissions"] == {"contents": "read"}
    assert "permissions" not in wf["jobs"]["build"]
    assert wf["jobs"]["deploy"]["permissions"] == {"pages": "write", "id-token": "write"}


def test_the_built_site_is_tested_before_it_is_uploaded() -> None:
    steps = _load()["jobs"]["build"]["steps"]
    runs = [str(s.get("run", "")) for s in steps]
    tested = runs.index("npm test")
    assert runs.index("npm run build") < tested
    uploaded = next(i for i, s in enumerate(steps) if "upload-pages-artifact" in s.get("uses", ""))
    assert tested < uploaded
    assert steps[uploaded]["with"]["path"] == "ui/dist"


def test_a_rule_or_data_change_rebuilds_the_page() -> None:
    triggers = _load()[True]  # YAML 1.1 reads the bare key `on` as True
    for event in ("push", "pull_request"):
        assert {"ui/**", "policies/starter.yaml"} <= set(triggers[event]["paths"])
    assert triggers["push"]["branches"] == ["main"]
