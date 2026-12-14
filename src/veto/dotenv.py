"""Read a `.env` file into the environment without overriding what is already set."""

from __future__ import annotations

import os
from pathlib import Path


def load_dotenv(path: Path) -> None:
    """Set KEY=VALUE lines from `path` that are not set yet. A missing file is fine.

    Blank lines, `# comments` and lines without `=` are skipped. A leading `export ` and one
    pair of matching quotes around the value are dropped. Nothing is expanded.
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
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value
