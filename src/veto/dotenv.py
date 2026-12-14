"""Read a `.env` file into the environment without overriding what is already set."""

from __future__ import annotations

import os
from pathlib import Path


def load_dotenv(path: Path) -> None:
    """Set KEY=VALUE lines from `path` that are not set yet. A missing file is fine.

    Blank lines, `# comments` and lines without `=` are skipped. Nothing is expanded or
    unquoted: the file is written by `veto init` and holds plain values.
    """
    try:
        text = path.read_text()
    except OSError:
        return
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip()
