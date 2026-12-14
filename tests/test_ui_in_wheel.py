"""The built wheel carries the dashboard, fonts included."""

import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.integration
def test_ui_files_are_in_the_built_wheel(tmp_path: Path) -> None:
    out = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    (wheel,) = tmp_path.glob("*.whl")
    names = set(zipfile.ZipFile(wheel).namelist())
    for needed in ("veto/ui/index.html", "veto/ui/app.js", "veto/ui/app.css", "veto/ui/tokens.css"):
        assert needed in names, needed
    assert any(n.startswith("veto/ui/fonts/") and n.endswith(".woff2") for n in names)
