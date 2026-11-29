"""Parsing for configuration values given as flags or environment variables."""

from __future__ import annotations

import re

_DURATION = re.compile(r"(\d+(?:\.\d+)?)(us|ms|s)")
_TO_MS = {"us": 0.001, "ms": 1.0, "s": 1000.0}


def parse_duration_ms(text: str) -> float:
    """Parse "50ms", "0.5s" or "250us" into milliseconds."""
    match = _DURATION.fullmatch(text)
    if match is None:
        raise ValueError(f"duration must look like 50ms, 0.5s or 250us, got {text!r}")
    return float(match.group(1)) * _TO_MS[match.group(2)]
