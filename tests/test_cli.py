from pathlib import Path

import pytest

from veto.cli import main, parse_addr


def test_no_subcommand_exits_2() -> None:
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2


def test_unknown_subcommand_exits_2() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["frobnicate"])
    assert exc.value.code == 2


def test_parse_addr() -> None:
    assert parse_addr("127.0.0.1:8080") == ("127.0.0.1", 8080)
    assert parse_addr("0.0.0.0:9") == ("0.0.0.0", 9)


@pytest.mark.parametrize("bad", ["nope", "host:", ":80", "h:notaport", "h:70000"])
def test_parse_addr_rejects_bad_values(bad: str) -> None:
    with pytest.raises(ValueError, match="addr"):
        parse_addr(bad)


@pytest.mark.parametrize("cmd", ["test"])
def test_unbuilt_commands_return_2(cmd: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([cmd]) == 2
    assert "not implemented yet" in capsys.readouterr().err


def test_serve_bad_addr_returns_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["serve", "--addr", "nope"]) == 2
    assert "addr" in capsys.readouterr().err


def test_empty_veto_addr_env_uses_default(monkeypatch: pytest.MonkeyPatch) -> None:
    from veto.cli import _build_parser

    monkeypatch.setenv("VETO_ADDR", "")
    assert _build_parser().parse_args(["serve"]).addr == "127.0.0.1:8080"


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", True),
        ("127.5.5.5", True),
        ("localhost", True),
        ("::1", True),
        ("0.0.0.0", False),
        ("10.0.0.4", False),
        ("example.com", False),
    ],
)
def test_is_loopback(host: str, expected: bool) -> None:
    from veto.cli import is_loopback

    assert is_loopback(host) is expected


def test_serve_bad_policies_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: 2\npolicies: []\n")
    assert main(["serve", "--policies", str(bad)]) == 2
    assert "bad.yaml" in capsys.readouterr().err


def test_serve_unknown_store_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["serve", "--store", "postgres"]) == 2
    assert 'store "postgres" is not available yet' in capsys.readouterr().err


def test_serve_bad_slow_eval_warn_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["serve", "--slow-eval-warn", "fast"]) == 2
    assert "duration" in capsys.readouterr().err


def test_serve_flags_read_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from veto.cli import _build_parser

    monkeypatch.setenv("VETO_POLICIES", "p.yaml")
    monkeypatch.setenv("VETO_STORE", "memory")
    monkeypatch.setenv("VETO_SLOW_EVAL_WARN", "5ms")
    args = _build_parser().parse_args(["serve"])
    assert (args.policies, args.store, args.slow_eval_warn) == ("p.yaml", "memory", "5ms")
