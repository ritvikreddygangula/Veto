"""The MCP demo depends on Veto, never the other way round (spec section 6)."""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
IMPORT = re.compile(r"^\s*(?:from|import)\s+(mcp|mcp_demo)\b", re.MULTILINE)


@pytest.mark.parametrize("package", ["src/veto", "sdk/python/veto_guard"])
def test_product_code_never_imports_mcp(package: str) -> None:
    files = list((REPO / package).rglob("*.py"))
    assert files
    assert [str(f) for f in files if IMPORT.search(f.read_text())] == []
