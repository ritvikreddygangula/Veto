import hashlib
import re
from pathlib import Path

from veto.policy import load_policies

TEXT = """\
version: 1
policies:
  - id: p1
    tools: [t]
    effect: block
    violation: 'true'
    message: m
"""


def reference(files: list[Path]) -> str:
    h = hashlib.sha256()
    for f in sorted(files, key=lambda x: x.name):
        h.update(f.name.encode() + b"\0" + f.read_bytes() + b"\0")
    return "sha256:" + h.hexdigest()[:12]


def test_version_format(tmp_path: Path) -> None:
    f = tmp_path / "p.yaml"
    f.write_text(TEXT)
    assert re.fullmatch(r"sha256:[0-9a-f]{12}", load_policies(f).version)


def test_version_stable_across_loads(tmp_path: Path) -> None:
    f = tmp_path / "p.yaml"
    f.write_text(TEXT)
    assert load_policies(f).version == load_policies(f).version


def test_version_changes_when_bytes_change(tmp_path: Path) -> None:
    f = tmp_path / "p.yaml"
    f.write_text(TEXT)
    before = load_policies(f).version
    f.write_text(TEXT + " ")
    assert load_policies(f).version != before


def test_version_changes_when_file_renamed(tmp_path: Path) -> None:
    f = tmp_path / "p.yaml"
    f.write_text(TEXT)
    before = load_policies(f).version
    g = tmp_path / "q.yaml"
    f.rename(g)
    assert load_policies(g).version != before


def test_version_matches_reference(tmp_path: Path) -> None:
    a = tmp_path / "b.yaml"
    b = tmp_path / "a.yml"
    a.write_text(TEXT)
    b.write_text(TEXT.replace("p1", "p2"))
    assert load_policies(tmp_path).version == reference([a, b])
    assert load_policies(a).version == reference([a])
