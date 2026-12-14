"""The image workflow: build, run it once, block a bad call, and only then push."""

from pathlib import Path
from typing import Any

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def _load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((WORKFLOWS / name).read_text())
    return data


def _steps(wf: dict[str, Any]) -> list[str]:
    return [str(s.get("run", "")) for s in wf["jobs"]["image"]["steps"]]


def test_it_is_called_by_the_release_and_can_be_run_by_hand() -> None:
    triggers = _load("publish-image.yml")[True]
    assert set(triggers) == {"workflow_call", "workflow_dispatch"}  # a tag trigger would never fire


def test_the_release_calls_it_after_the_tag_with_the_version() -> None:
    image = _load("publish-server.yml")["jobs"]["image"]
    assert image["uses"] == "./.github/workflows/publish-image.yml"
    assert image["needs"] == ["check", "tag"]
    assert image["with"] == {"version": "${{ needs.check.outputs.version }}"}
    assert image["permissions"] == {"contents": "read", "packages": "write"}


def test_the_image_is_smoke_tested_before_it_is_pushed() -> None:
    runs = _steps(_load("publish-image.yml"))
    smoke = next(i for i, r in enumerate(runs) if "scripts/smoke_image.py" in r)
    push = next(i for i, r in enumerate(runs) if "docker push" in r)
    assert smoke < push


def test_it_pushes_the_version_and_latest_to_ghcr_in_lowercase() -> None:
    text = (WORKFLOWS / "publish-image.yml").read_text()
    assert "ghcr.io/${{ github.repository_owner }}/veto-server" in text
    assert "tr '[:upper:]' '[:lower:]'" in text
    assert 'docker push "$REPO:$VERSION"' in text
    assert 'docker push "$REPO:latest"' in text
