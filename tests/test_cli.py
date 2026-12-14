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
    assert main(["serve", "--store", "redis"]) == 2
    assert 'store must be "memory" or "postgres", got "redis"' in capsys.readouterr().err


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


@pytest.mark.parametrize("name", ["VETO_APPROVAL_WEBHOOK", "VETO_PUBLIC_URL"])
def test_serve_rejects_a_non_http_url_in_the_environment(
    name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(name, "ftp://example.com/hook")
    assert main(["serve", "--addr", "127.0.0.1:18080", "--policies", "./policies"]) == 2
    err = capsys.readouterr().err
    assert name in err and "http" in err


def test_serve_wires_the_admin_token_and_webhook(monkeypatch: pytest.MonkeyPatch) -> None:
    import veto.cli as cli
    from veto.api.notify import WebhookNotifier

    seen: dict[str, object] = {}

    class FakeServer:
        started = True

        def __init__(self, config: object) -> None: ...

        def run(self) -> None: ...

    def fake_create_app(engine: object, store: object, **kw: object) -> object:
        seen.update(kw)
        return object()

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli, "create_app", fake_create_app)
    monkeypatch.setenv("VETO_ADMIN_TOKEN", "tok")
    monkeypatch.setenv("VETO_APPROVAL_WEBHOOK", "https://hooks.example.com/x")
    monkeypatch.setenv("VETO_PUBLIC_URL", "https://veto.example.com")
    assert main(["serve", "--addr", "127.0.0.1:18080", "--policies", "./policies"]) == 0
    assert seen["admin_token"] == "tok"
    assert isinstance(seen["notifier"], WebhookNotifier)


def test_serve_without_webhook_or_token_passes_none(monkeypatch: pytest.MonkeyPatch) -> None:
    import veto.cli as cli

    seen: dict[str, object] = {}

    class FakeServer:
        started = True

        def __init__(self, config: object) -> None: ...

        def run(self) -> None: ...

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli, "create_app", lambda engine, store, **kw: seen.update(kw) or object())
    for name in (
        "VETO_ADMIN_TOKEN",
        "VETO_APPROVAL_WEBHOOK",
        "VETO_PUBLIC_URL",
        "VETO_FEEDBACK_REDACT",
        "VETO_POLICY_POLL",
        "VETO_CONTEXT_TOKEN",
        "VETO_SUGGEST_MIN_SHADOW",
        "VETO_AUTO_POLL",
        "VETO_MODE",
    ):
        monkeypatch.delenv(name, raising=False)
    assert main(["serve", "--addr", "127.0.0.1:18080", "--policies", "./policies"]) == 0
    assert seen == {
        "suggest_min_shadow": 20,
        "admin_token": None,
        "context_token": None,
        "notifier": None,
        "feedback_redact": (),
        "policy_poll_seconds": 3.0,
        "auto_poll_seconds": 30.0,
        "mode": "enforce",
    }


def test_serve_reads_the_policy_poll_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    import veto.cli as cli

    seen: dict[str, object] = {}

    class FakeServer:
        started = True

        def __init__(self, config: object) -> None: ...

        def run(self) -> None: ...

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli, "create_app", lambda engine, store, **kw: seen.update(kw) or object())
    for value, expected in (("500ms", 0.5), ("2s", 2.0), ("0", 0.0)):
        monkeypatch.setenv("VETO_POLICY_POLL", value)
        assert main(["serve", "--addr", "127.0.0.1:18080", "--policies", "./policies"]) == 0
        assert seen["policy_poll_seconds"] == expected


def test_a_bad_policy_poll_exits_2_naming_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("VETO_POLICY_POLL", "abc")
    assert main(["serve", "--addr", "127.0.0.1:18080", "--policies", "./policies"]) == 2
    assert "VETO_POLICY_POLL" in capsys.readouterr().err


def test_serve_reads_the_suggestion_shadow_minimum(monkeypatch: pytest.MonkeyPatch) -> None:
    import veto.cli as cli

    seen: dict[str, object] = {}

    class FakeServer:
        started = True

        def __init__(self, config: object) -> None: ...

        def run(self) -> None: ...

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli, "create_app", lambda engine, store, **kw: seen.update(kw) or object())
    for value, expected in (("0", 0), ("7", 7)):
        monkeypatch.setenv("VETO_SUGGEST_MIN_SHADOW", value)
        assert main(["serve", "--addr", "127.0.0.1:18080", "--policies", "./policies"]) == 0
        assert seen["suggest_min_shadow"] == expected


@pytest.mark.parametrize("bad", ["abc", "-1", "2.5", " "])
def test_a_bad_suggestion_minimum_exits_2_naming_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], bad: str
) -> None:
    monkeypatch.setenv("VETO_SUGGEST_MIN_SHADOW", bad)
    assert main(["serve", "--addr", "127.0.0.1:18080", "--policies", "./policies"]) == 2
    assert "VETO_SUGGEST_MIN_SHADOW" in capsys.readouterr().err


def test_serve_reads_the_auto_poll_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    import veto.cli as cli

    seen: dict[str, object] = {}

    class FakeServer:
        started = True

        def __init__(self, config: object) -> None: ...

        def run(self) -> None: ...

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli, "create_app", lambda engine, store, **kw: seen.update(kw) or object())
    for value, expected in (("1s", 1.0), ("500ms", 0.5), ("0", 0.0)):
        monkeypatch.setenv("VETO_AUTO_POLL", value)
        assert main(["serve", "--addr", "127.0.0.1:18080", "--policies", "./policies"]) == 0
        assert seen["auto_poll_seconds"] == expected


def test_a_bad_auto_poll_exits_2_naming_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("VETO_AUTO_POLL", "abc")
    assert main(["serve", "--addr", "127.0.0.1:18080", "--policies", "./policies"]) == 2
    assert "VETO_AUTO_POLL" in capsys.readouterr().err


def test_serve_passes_the_context_token(monkeypatch: pytest.MonkeyPatch) -> None:
    import veto.cli as cli

    seen: dict[str, object] = {}

    class FakeServer:
        started = True

        def __init__(self, config: object) -> None: ...

        def run(self) -> None: ...

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli, "create_app", lambda engine, store, **kw: seen.update(kw) or object())
    monkeypatch.setenv("VETO_CONTEXT_TOKEN", "ctx")
    monkeypatch.setenv("VETO_ADMIN_TOKEN", "adm")
    assert main(["serve", "--addr", "127.0.0.1:18080", "--policies", "./policies"]) == 0
    assert seen["context_token"] == "ctx"


def test_serve_refuses_a_context_token_equal_to_the_admin_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("VETO_CONTEXT_TOKEN", "same")
    monkeypatch.setenv("VETO_ADMIN_TOKEN", "same")
    assert main(["serve", "--addr", "127.0.0.1:18080", "--policies", "./policies"]) == 2
    err = capsys.readouterr().err
    assert "VETO_CONTEXT_TOKEN" in err and "differ" in err and "same" not in err
