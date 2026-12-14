"""Rules every dashboard file must keep: no HTML injection, no inline code, no remote loads."""

import re
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parents[1] / "src" / "veto" / "ui"
JS = sorted(UI.rglob("*.js"))
CSS = sorted(UI.rglob("*.css"))
FORBIDDEN = (
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function",
)


def test_there_are_dashboard_files() -> None:
    assert (UI / "index.html").exists() and JS and CSS


@pytest.mark.parametrize("path", JS, ids=lambda p: p.name)
def test_no_ui_script_uses_dangerous_dom_apis(path: Path) -> None:
    text = path.read_text()
    assert [w for w in FORBIDDEN if w in text] == []


def test_index_has_no_inline_style_or_script_or_remote_url() -> None:
    html = (UI / "index.html").read_text()
    assert not re.search(r"<style\b", html)
    assert not re.search(r"\sstyle\s*=", html)
    assert not re.search(r"<script(?![^>]*\bsrc=)", html)  # every script has a src
    assert not re.search(r"\son[a-z]+\s*=", html)  # no inline handlers
    assert not re.search(r"(src|href)\s*=\s*[\"']https?:", html)


@pytest.mark.parametrize("path", [*JS, *CSS], ids=lambda p: p.name)
def test_no_file_loads_anything_remote(path: Path) -> None:
    text = path.read_text()
    assert not re.search(r"https?://(?!127\.0\.0\.1|localhost)", text), "remote URL"
    assert "@import" not in text


def test_the_token_is_never_put_in_a_url_or_local_storage() -> None:
    for path in JS:
        text = path.read_text()
        assert "localStorage" not in text, path.name
        assert not re.search(r"[?&]token=", text), path.name
