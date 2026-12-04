"""The MCP demo depends on Veto, never the other way round (spec section 6)."""

import ast
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _imports(path: Path) -> set[str]:
    """The top-level packages a file imports, wherever in the file it does so."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
    return found


@pytest.mark.parametrize("package", ["src/veto", "sdk/python/veto_guard"])
def test_product_code_never_imports_mcp(package: str) -> None:
    files = list((REPO / package).rglob("*.py"))
    assert files
    assert [str(f) for f in files if _imports(f) & {"mcp", "mcp_types", "mcp_demo"}] == []
