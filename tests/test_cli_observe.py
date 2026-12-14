"""VETO_MODE picks enforce (default) or observe for `veto serve`."""

import pytest

from veto.cli import main

ARGS = ["serve", "--addr", "127.0.0.1:18080", "--policies", "./policies"]


def _fake_serve(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    import veto.cli as cli

    seen: dict[str, object] = {}

    class FakeServer:
        started = True

        def __init__(self, config: object) -> None: ...

        def run(self) -> None: ...

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli, "create_app", lambda engine, store, **kw: seen.update(kw) or object())
    return seen


def test_the_default_mode_is_enforce(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _fake_serve(monkeypatch)
    monkeypatch.delenv("VETO_MODE", raising=False)
    assert main(ARGS) == 0
    assert seen["mode"] == "enforce"


@pytest.mark.parametrize("value", ["observe", "enforce"])
def test_serve_reads_the_mode(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    seen = _fake_serve(monkeypatch)
    monkeypatch.setenv("VETO_MODE", value)
    assert main(ARGS) == 0
    assert seen["mode"] == value


def test_an_empty_mode_means_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _fake_serve(monkeypatch)
    monkeypatch.setenv("VETO_MODE", "")  # like the other VETO_* settings
    assert main(ARGS) == 0
    assert seen["mode"] == "enforce"


@pytest.mark.parametrize("bad", ["Observe", "off", "shadow"])
def test_a_bad_mode_exits_2_naming_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], bad: str
) -> None:
    _fake_serve(monkeypatch)
    monkeypatch.setenv("VETO_MODE", bad)
    assert main(ARGS) == 2
    assert "VETO_MODE" in capsys.readouterr().err
