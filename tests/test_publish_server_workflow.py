"""The server publish workflow mirrors the SDK one: new version, smoke test, approval, tag."""

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "publish-server.yml"


def _load() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(WORKFLOW.read_text())
    return data


def _runs(job: str) -> str:
    return " ".join(str(s.get("run", "")) for s in _load()["jobs"][job]["steps"])


def test_runs_on_server_changes_to_main_and_by_hand() -> None:
    triggers = _load()[True]
    assert triggers["push"]["branches"] == ["main"]
    assert "src/**" in triggers["push"]["paths"] and "pyproject.toml" in triggers["push"]["paths"]
    assert set(triggers) == {"push", "workflow_dispatch"}


def test_only_main_can_publish_and_releases_do_not_overlap() -> None:
    wf = _load()
    assert wf["jobs"]["check"]["if"] == "github.ref == 'refs/heads/main'"
    assert wf["concurrency"] == {"group": "publish-server", "cancel-in-progress": False}


def test_a_version_already_on_pypi_stops_before_the_build() -> None:
    jobs = _load()["jobs"]
    assert "https://pypi.org/pypi/veto-server/$version/json" in _runs("check")
    assert jobs["build"]["if"] == "needs.check.outputs.new == 'true'"


def test_build_tests_and_smoke_runs_the_wheel_before_anything_is_published() -> None:
    build = _runs("build")
    assert "make test" in build
    assert "uv build" in build
    assert "scripts/smoke_wheel.py" in build


def test_permissions_are_split_by_job_and_publish_waits_for_approval() -> None:
    jobs = _load()["jobs"]
    assert jobs["publish"]["permissions"] == {"id-token": "write"}
    assert jobs["publish"]["environment"]["name"] == "pypi"
    assert jobs["tag"]["permissions"] == {"contents": "write"}
    assert jobs["tag"]["needs"] == ["check", "publish"]


def test_the_release_is_tagged_as_veto_server() -> None:
    assert 'git tag "veto-server-v${VERSION}" "$GITHUB_SHA"' in _runs("tag")


def test_the_distribution_is_veto_server_with_both_console_scripts() -> None:
    import tomllib

    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    assert project["name"] == "veto-server"
    assert project["scripts"] == {"veto": "veto.cli:main", "veto-server": "veto.cli:main"}
