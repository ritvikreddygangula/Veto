"""The SDK publish workflow must only publish from a version tag, through the protected env."""

from pathlib import Path
from typing import Any

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "publish-sdk.yml"


def _load() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(WORKFLOW.read_text())
    return data


def test_runs_only_on_sdk_version_tags() -> None:
    triggers = _load()[True]  # YAML 1.1 reads the bare key `on` as True
    assert triggers == {"push": {"tags": ["veto-guard-v*"]}}


def test_only_the_publish_job_can_mint_a_pypi_token() -> None:
    wf = _load()
    assert wf["permissions"] == {"contents": "read"}
    jobs = wf["jobs"]
    assert jobs["publish"]["permissions"] == {"id-token": "write"}
    assert jobs["publish"]["environment"]["name"] == "pypi"
    assert jobs["publish"]["needs"] == "build"
    assert "permissions" not in jobs["build"]


def test_publish_uses_trusted_publishing_without_secrets() -> None:
    text = WORKFLOW.read_text()
    assert "pypa/gh-action-pypi-publish" in text
    assert "secrets." not in text and "password" not in text


def test_build_checks_tag_matches_version_and_wheel_contents() -> None:
    steps = " ".join(str(s.get("run", "")) for s in _load()["jobs"]["build"]["steps"])
    assert "GITHUB_REF_NAME" in steps and "sdk/python/pyproject.toml" in steps
    assert "uv build sdk/python" in steps
    assert "veto_guard/" in steps
