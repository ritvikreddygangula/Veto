"""Inputs found in review that must give PolicyError, never another exception."""

import os
from pathlib import Path

import pytest

from veto.policy import PolicyError, load_policies


def _policy_file(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "p.yaml"
    path.write_text(body)
    return path


def test_id_with_trailing_newline_rejected(tmp_path: Path) -> None:
    body = (
        'version: 1\npolicies:\n  - id: "p1\\n"\n    tools: [t]\n'
        "    effect: block\n    violation: 'true'\n    message: m\n"
    )
    with pytest.raises(PolicyError, match="'id' must match"):
        load_policies(_policy_file(tmp_path, body))


def test_duplicate_key_in_policy_rejected(tmp_path: Path) -> None:
    body = (
        "version: 1\npolicies:\n  - id: p1\n    tools: [t]\n    effect: block\n"
        "    effect: warn\n    violation: 'true'\n    message: m\n"
    )
    with pytest.raises(PolicyError, match="duplicate key 'effect'") as exc:
        load_policies(_policy_file(tmp_path, body))
    assert exc.value.file == str(tmp_path / "p.yaml")


def test_deeply_nested_yaml_is_policy_error(tmp_path: Path) -> None:
    body = "x: " + "[" * 2000 + "]" * 2000 + "\n"
    with pytest.raises(PolicyError, match="nested too deeply"):
        load_policies(_policy_file(tmp_path, body))


def test_overlong_path_is_policy_error(tmp_path: Path) -> None:
    with pytest.raises(PolicyError):
        load_policies(tmp_path / ("x" * 300 + ".yaml"))


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_unreadable_directory_is_policy_error(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "a.yaml").write_text("version: 1\npolicies: []\n")
    locked.chmod(0)
    try:
        with pytest.raises(PolicyError, match="cannot read"):
            load_policies(locked)
    finally:
        locked.chmod(0o755)
