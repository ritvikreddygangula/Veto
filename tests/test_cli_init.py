"""`veto init` writes starter rules and a private .env; the other commands then read that .env."""

import os
import stat
from pathlib import Path

import pytest

from veto.cli import bundled_policies, main
from veto.dotenv import load_dotenv


def _token(env: Path) -> str:
    (line,) = [ln for ln in env.read_text().splitlines() if ln.startswith("VETO_ADMIN_TOKEN=")]
    return line.split("=", 1)[1]


def test_init_writes_rules_and_env(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["init", "--dir", str(tmp_path)]) == 0
    rules = tmp_path / "policies" / "starter.yaml"
    assert rules.read_bytes() == (bundled_policies() / "starter.yaml").read_bytes()
    assert _token(tmp_path / ".env")


def test_env_file_is_0600(tmp_path: Path) -> None:
    main(["init", "--dir", str(tmp_path)])
    assert stat.S_IMODE((tmp_path / ".env").stat().st_mode) == 0o600


def test_token_is_random_and_long(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    main(["init", "--dir", str(a)])
    main(["init", "--dir", str(b)])
    ta, tb = _token(a / ".env"), _token(b / ".env")
    assert ta != tb
    assert len(ta) >= 32


def test_init_refuses_to_overwrite_and_writes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / ".env").write_text("VETO_ADMIN_TOKEN=mine\n")
    assert main(["init", "--dir", str(tmp_path)]) == 1
    assert (tmp_path / ".env").read_text() == "VETO_ADMIN_TOKEN=mine\n"
    assert not (tmp_path / "policies").exists()  # nothing was written, not even the rules
    assert ".env" in capsys.readouterr().err


def test_force_overwrites(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("VETO_ADMIN_TOKEN=mine\n")
    assert main(["init", "--dir", str(tmp_path), "--force"]) == 0
    assert _token(tmp_path / ".env") != "mine"
    assert (tmp_path / "policies" / "starter.yaml").exists()


def test_printed_help_names_the_serve_command_and_the_snippet(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["init", "--dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert "veto serve" in out
    assert "http://127.0.0.1:8080" in out
    assert "@run.guard" in out
    assert _token(tmp_path / ".env") not in out  # the token stays in the file, not on screen


def test_dotenv_fills_missing_variables_but_never_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = tmp_path / ".env"
    env.write_text("# comment\nA_ONE=1\nA_TWO = two words \nA_SET=from-file\nnot a line\n\n")
    monkeypatch.setenv("A_SET", "from-shell")
    for name in ("A_ONE", "A_TWO"):
        monkeypatch.setenv(name, "x")  # so the test's own cleanup restores "absent"
        monkeypatch.delenv(name)
    load_dotenv(env)
    assert os.environ["A_ONE"] == "1"
    assert os.environ["A_TWO"] == "two words"
    assert os.environ["A_SET"] == "from-shell"


def test_a_missing_dotenv_is_fine(tmp_path: Path) -> None:
    load_dotenv(tmp_path / ".env")


def test_serve_picks_up_the_token_from_the_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import veto.cli as cli

    seen: dict[str, object] = {}

    class FakeServer:
        started = True

        def __init__(self, config: object) -> None: ...

        def run(self) -> None: ...

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli, "create_app", lambda engine, store, **kw: seen.update(kw) or object())
    monkeypatch.setenv("VETO_ADMIN_TOKEN", "x")  # so cleanup restores "absent" after load_dotenv
    monkeypatch.delenv("VETO_ADMIN_TOKEN")
    monkeypatch.chdir(tmp_path)
    main(["init"])
    token = _token(tmp_path / ".env")
    assert "VETO_ADMIN_TOKEN" not in os.environ  # init does not export it
    assert main(["serve", "--addr", "127.0.0.1:18080"]) == 0
    assert seen["admin_token"] == token


def test_dotenv_accepts_export_prefixes_and_quoted_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = tmp_path / ".env"
    env.write_text('export B_ONE=1\nB_TWO="two words"\nB_THREE=\'three\'\nB_FOUR="unterminated\n')
    for name in ("B_ONE", "B_TWO", "B_THREE", "B_FOUR"):
        monkeypatch.setenv(name, "x")
        monkeypatch.delenv(name)
    load_dotenv(env)
    assert os.environ["B_ONE"] == "1"
    assert os.environ["B_TWO"] == "two words"
    assert os.environ["B_THREE"] == "three"
    assert os.environ["B_FOUR"] == '"unterminated'
    assert "export B_ONE" not in os.environ
