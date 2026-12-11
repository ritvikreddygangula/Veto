"""The SDK publish workflow: a new version merged to main is published, after approval.

Merging a version bump in sdk/python/pyproject.toml starts it. A version already on PyPI
stops it before anything is built. The publish waits in the protected `pypi` environment
for a reviewer, and only then is the release tagged.
"""

from pathlib import Path
from typing import Any

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "publish-sdk.yml"


def _load() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(WORKFLOW.read_text())
    return data


def _runs(job: str) -> str:
    return " ".join(str(s.get("run", "")) for s in _load()["jobs"][job]["steps"])


def test_runs_on_sdk_changes_to_main_and_by_hand() -> None:
    triggers = _load()[True]  # YAML 1.1 reads the bare key `on` as True
    assert triggers["push"] == {
        "branches": ["main"],
        "paths": ["sdk/python/**", ".github/workflows/publish-sdk.yml"],
    }
    assert set(triggers) == {"push", "workflow_dispatch"}  # no tag trigger any more


def test_only_main_can_publish_even_by_hand() -> None:
    assert _load()["jobs"]["check"]["if"] == "github.ref == 'refs/heads/main'"


def test_releases_never_run_side_by_side() -> None:
    assert _load()["concurrency"] == {"group": "publish-sdk", "cancel-in-progress": False}


def test_a_version_already_on_pypi_stops_before_the_build() -> None:
    jobs = _load()["jobs"]
    check = _runs("check")
    assert "sdk/python/pyproject.toml" in check
    assert "https://pypi.org/pypi/veto-guard/$version/json" in check
    # 404 means new, 200 means published; anything else is an error, not a guess.
    assert '"404"' in check and '"200"' in check and "exit 1" in check
    assert set(jobs["check"]["outputs"]) == {"version", "new"}
    assert jobs["build"]["needs"] == "check"
    assert jobs["build"]["if"] == "needs.check.outputs.new == 'true'"


def test_build_tests_the_sdk_and_checks_the_wheel() -> None:
    build = _runs("build")
    assert "make sdk-test" in build
    assert "uv build sdk/python" in build
    assert "veto_guard/" in build


def test_permissions_are_split_by_job() -> None:
    wf = _load()
    assert wf["permissions"] == {"contents": "read"}
    jobs = wf["jobs"]
    # Only publish can mint a PyPI token, and only after a reviewer approves it.
    assert jobs["publish"]["permissions"] == {"id-token": "write"}
    assert jobs["publish"]["environment"]["name"] == "pypi"
    assert jobs["publish"]["needs"] == "build"
    # Only tag can write to the repo, and only after the publish succeeded.
    assert jobs["tag"]["permissions"] == {"contents": "write"}
    assert jobs["tag"]["needs"] == ["check", "publish"]
    for name in ("check", "build"):
        assert "permissions" not in jobs[name]


def test_the_release_is_tagged_at_the_published_commit() -> None:
    tag = _runs("tag")
    assert 'git tag "veto-guard-v${VERSION}" "$GITHUB_SHA"' in tag
    assert 'git push origin "veto-guard-v${VERSION}"' in tag
    env = _load()["jobs"]["tag"]["steps"][-1]["env"]
    assert env == {"VERSION": "${{ needs.check.outputs.version }}"}


def test_publish_uses_trusted_publishing_without_secrets() -> None:
    text = WORKFLOW.read_text()
    assert "pypa/gh-action-pypi-publish" in text
    assert "secrets." not in text and "password" not in text
