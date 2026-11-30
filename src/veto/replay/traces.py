"""Load and validate JSONL trace files (spec section 14)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

EXPECTATIONS = ("allow", "block", "require_approval")
_REQUIRED = {"run_id", "step", "tool", "expect"}
_OPTIONAL = {"args", "expect_policies", "result", "at", "note"}


class TraceError(Exception):
    """A trace file could not be read or is invalid."""

    def __init__(self, file: str, line: int | None, reason: str) -> None:
        self.file = file
        self.line = line
        self.reason = reason
        where = f"{file}:{line}" if line is not None else file
        super().__init__(f"{where}: {reason}")


@dataclass(frozen=True, slots=True)
class TraceLine:
    file: str
    line: int
    run_id: str
    step: int
    tool: str
    args: dict[str, Any]
    expect: str
    expect_policies: tuple[str, ...] | None
    result: dict[str, Any]
    at: datetime | None
    note: str


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not valid JSON")


def _text(obj: dict[str, Any], key: str, default: str | None = None) -> str:
    value = obj.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    return value


def _object(obj: dict[str, Any], key: str) -> dict[str, Any]:
    value = obj.get(key, {})
    if not isinstance(value, dict):
        raise ValueError(f"{key} must be an object")
    return value


def _parse_at(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError("at must be an RFC 3339 string")
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"at is not a valid RFC 3339 timestamp: {value!r}") from None
    if at.utcoffset() is None:
        raise ValueError(f"at needs a UTC offset (Z or +hh:mm): {value!r}")
    return at


def _parse_line(file: str, number: int, obj: Any) -> TraceLine:
    if not isinstance(obj, dict):
        raise ValueError("each line must be a JSON object")
    unknown = sorted(set(obj) - _REQUIRED - _OPTIONAL)
    if unknown:
        raise ValueError(f"unknown field(s): {', '.join(unknown)}")
    missing = sorted(_REQUIRED - set(obj))
    if missing:
        raise ValueError(f"missing field(s): {', '.join(missing)}")
    step = obj["step"]
    if not isinstance(step, int) or isinstance(step, bool) or step < 1:
        raise ValueError("step must be an integer >= 1")
    expect = obj["expect"]
    if expect not in EXPECTATIONS:
        raise ValueError(f"expect must be one of {', '.join(EXPECTATIONS)}")
    policies = obj.get("expect_policies")
    if policies is not None and (
        not isinstance(policies, list) or not all(isinstance(p, str) for p in policies)
    ):
        raise ValueError("expect_policies must be a list of strings")
    return TraceLine(
        file=file,
        line=number,
        run_id=_text(obj, "run_id"),
        step=step,
        tool=_text(obj, "tool"),
        args=_object(obj, "args"),
        expect=expect,
        expect_policies=None if policies is None else tuple(policies),
        result=_object(obj, "result"),
        at=_parse_at(obj["at"]) if "at" in obj else None,
        note=_text(obj, "note", ""),
    )


def _load_file(path: Path) -> list[TraceLine]:
    name = str(path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise TraceError(name, None, f"cannot read trace file: {exc}") from exc
    lines: list[TraceLine] = []
    seen: set[tuple[str, int]] = set()
    # Split on \n only: str.splitlines also splits on U+2028 and others, which are
    # legal inside a JSON string.
    for number, raw in enumerate(text.split("\n"), start=1):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw, parse_constant=_reject_constant)
            line = _parse_line(name, number, obj)
        except ValueError as exc:  # JSONDecodeError is a ValueError
            raise TraceError(name, number, str(exc)) from exc
        key = (line.run_id, line.step)
        if key in seen:
            raise TraceError(name, number, f"duplicate step {line.step} in run {line.run_id!r}")
        seen.add(key)
        lines.append(line)
    return lines


def load_traces(path: str | Path) -> list[TraceLine]:
    """Load one trace file, or every *.jsonl under a directory in sorted path order."""
    root = Path(path)
    if root.is_dir():
        files = sorted(p for p in root.rglob("*.jsonl") if p.is_file())
        if not files:
            raise TraceError(str(root), None, "no .jsonl files found")
    elif root.is_file():
        files = [root]
    else:
        raise TraceError(str(root), None, "trace path does not exist")
    return [line for f in files for line in _load_file(f)]
