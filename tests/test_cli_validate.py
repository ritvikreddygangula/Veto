import re
from pathlib import Path

import pytest

from veto.cli import main

BAD_CEL = """\
version: 1
policies:
  - id: broken
    tools: [t]
    effect: block
    violation: 'call.args.amount >'
    message: m
"""


def test_validate_starter_ok(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", "--policies", "policies"]) == 0
    assert re.fullmatch(r"ok: 5 policies, sha256:[0-9a-f]{12}\n", capsys.readouterr().out)


def test_validate_invalid_file_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: 1\npolicies:\n  - id: p1\n    tools: []\n")
    assert main(["validate", "--policies", str(bad)]) == 2
    err = capsys.readouterr().err
    assert "bad.yaml" in err
    assert "p1" in err


def test_validate_bad_cel_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(BAD_CEL)
    assert main(["validate", "--policies", str(bad)]) == 2
    err = capsys.readouterr().err
    assert "invalid violation expression" in err
    assert "broken" in err


def test_validate_uses_veto_policies_env(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("VETO_POLICIES", "policies/starter.yaml")
    assert main(["validate"]) == 0
    assert capsys.readouterr().out.startswith("ok: 5 policies")
