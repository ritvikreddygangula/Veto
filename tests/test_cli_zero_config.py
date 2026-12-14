"""`veto serve` with no rules folder falls back to the bundled starter rules."""

from pathlib import Path

import pytest

from veto.cli import bundled_policies, main
from veto.policy import load_policies


def _capture(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    import veto.cli as cli

    seen: dict[str, object] = {}

    class FakeServer:
        started = True

        def __init__(self, config: object) -> None: ...

        def run(self) -> None: ...

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(
        cli, "create_app", lambda engine, store, **kw: seen.update(engine=engine) or object()
    )
    monkeypatch.delenv("VETO_POLICIES", raising=False)
    return seen


def test_serve_with_no_policies_dir_uses_the_bundled_starter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen = _capture(monkeypatch)
    monkeypatch.chdir(tmp_path)
    assert main(["serve", "--addr", "127.0.0.1:18080"]) == 0
    expected = load_policies(bundled_policies()).version
    assert seen["engine"].policy_version == expected  # type: ignore[attr-defined]


def test_serve_prefers_the_policies_dir_in_the_current_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen = _capture(monkeypatch)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "policies").mkdir()
    (tmp_path / "policies" / "one.yaml").write_text(
        "version: 1\npolicies:\n  - id: only\n    tools: [t]\n    effect: block\n"
        '    violation: "true"\n    message: not allowed\n'
    )
    assert main(["serve", "--addr", "127.0.0.1:18080"]) == 0
    assert [p.id for p in seen["engine"].policies] == ["only"]  # type: ignore[attr-defined]
