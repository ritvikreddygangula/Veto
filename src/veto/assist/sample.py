"""Where the calls a check looks at come from."""

from __future__ import annotations

from pathlib import Path

from veto.replay.traces import TraceLine, load_traces


def traces_sample(path: str | Path) -> list[TraceLine]:
    """Trace files, labeled or not: a file or a directory of .jsonl."""
    return load_traces(path)
