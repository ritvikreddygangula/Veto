import os
from pathlib import Path

import pytest

from veto.assist.writer import WriteError, append_rule
from veto.policy import Policy, load_policies

BASE = """\
# the team's rules
version: 1
policies:
  # refunds are capped
  - id: first
    description: One.
    tools: [a]
    effect: block
    violation: "true"
    message: No.
"""


def _policy(pid: str = "second") -> Policy:
    return Policy(
        id=pid,
        description="Two.",
        tools=("b",),
        effect="block",
        violation="call.args.x > 1",
        message="No x.",
        on_error="violate",
        source="draft",
    )


def _file(tmp_path: Path, text: str = BASE) -> Path:
    path = tmp_path / "rules.yaml"
    path.write_text(text)
    return path


def test_the_rule_is_added_after_the_existing_ones_and_comments_survive(tmp_path: Path) -> None:
    path = _file(tmp_path)
    append_rule(path, _policy())
    text = path.read_text()
    assert text.startswith(BASE)  # every original byte is still there, in place
    assert [p.id for p in load_policies(path).policies] == ["first", "second"]


def test_a_duplicate_id_is_refused_and_the_file_is_unchanged(tmp_path: Path) -> None:
    path = _file(tmp_path)
    with pytest.raises(WriteError, match="already"):
        append_rule(path, _policy("first"))
    assert path.read_text() == BASE


def test_a_file_without_a_final_newline_works(tmp_path: Path) -> None:
    path = _file(tmp_path, BASE.rstrip("\n"))
    append_rule(path, _policy())
    assert [p.id for p in load_policies(path).policies] == ["first", "second"]


def test_a_file_with_another_key_after_the_rules_is_refused(tmp_path: Path) -> None:
    text = BASE + "extra: 1\n"
    path = _file(tmp_path, text)
    with pytest.raises(WriteError, match="end"):
        append_rule(path, _policy())
    assert path.read_text() == text


def test_a_missing_file_and_a_directory_are_refused(tmp_path: Path) -> None:
    with pytest.raises(WriteError, match="not a file"):
        append_rule(tmp_path / "nope.yaml", _policy())
    with pytest.raises(WriteError, match="not a file"):
        append_rule(tmp_path, _policy())


def test_the_original_survives_a_failure_after_the_temp_file_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _file(tmp_path)

    def boom(*_: object) -> None:
        raise OSError("disk went away")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(WriteError, match="disk went away"):
        append_rule(path, _policy())
    assert path.read_text() == BASE
    assert [p.name for p in tmp_path.iterdir()] == ["rules.yaml"]  # no temp file left behind


def test_writing_twice_is_refused_the_second_time(tmp_path: Path) -> None:
    path = _file(tmp_path)
    append_rule(path, _policy())
    after_first = path.read_text()
    with pytest.raises(WriteError, match="already"):
        append_rule(path, _policy())
    assert path.read_text() == after_first


def test_a_file_that_does_not_load_is_refused_unchanged(tmp_path: Path) -> None:
    text = "version: 1\npolicies: [\n"
    path = _file(tmp_path, text)
    with pytest.raises(WriteError):
        append_rule(path, _policy())
    assert path.read_text() == text


def test_the_file_mode_is_kept(tmp_path: Path) -> None:
    path = _file(tmp_path)
    path.chmod(0o640)
    append_rule(path, _policy())
    assert path.stat().st_mode & 0o777 == 0o640


def test_a_symlinked_policy_file_stays_a_symlink_and_the_target_gets_the_rule(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    target = real / "rules.yaml"
    target.write_text(BASE)
    link = tmp_path / "link.yaml"
    link.symlink_to(target)
    append_rule(link, _policy())
    assert link.is_symlink()
    assert [p.id for p in load_policies(target).policies] == ["first", "second"]
