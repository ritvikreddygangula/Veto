import os
import subprocess
import sys

import pytest

from veto.cli import _build_parser, main


@pytest.fixture(autouse=True)
def _no_env_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VETO_DATABASE_URL", raising=False)
    monkeypatch.delenv("VETO_STORE", raising=False)


def test_database_url_flag_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VETO_DATABASE_URL", "postgresql://x/y")
    assert _build_parser().parse_args(["serve"]).database_url == "postgresql://x/y"


def test_postgres_without_database_url_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["serve", "--store", "postgres"]) == 2
    assert "--database-url" in capsys.readouterr().err


def test_unreachable_database_exits_1_without_leaking_password() -> None:
    url = "postgresql://veto:s3cret-pw@127.0.0.1:1/veto?connect_timeout=1"
    proc = subprocess.run(
        [sys.executable, "-m", "veto.cli", "serve", "--store", "postgres", "--database-url", url],
        capture_output=True,
        text=True,
        timeout=30,
        env={k: v for k, v in os.environ.items() if not k.startswith("VETO_")},
    )
    assert proc.returncode == 1
    assert "cannot connect to database" in proc.stderr
    assert "Traceback" not in proc.stderr
    assert "s3cret-pw" not in proc.stderr


def test_malformed_database_url_exits_2_without_leaking_password(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(
        ["serve", "--store", "postgres", "--database-url", "postgres//veto:s3cret-pw@h:5432/db"]
    )
    err = capsys.readouterr().err
    assert code == 2
    assert "--database-url" in err and "s3cret-pw" not in err
