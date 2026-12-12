"""The scope of a suggested rule: which calls it is about, as a CEL clause and in Python.

A scope is built only from checked names and literals; nothing from a sentence, a reason or a
tool result is pasted into CEL. `scope_matches` is the Python mirror of `scope_clause`, used to
tell which calls a suggestion was meant to change.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from veto.feedback import _same

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
SAFE_STRING = re.compile(r"[ !#-\[\]-~]{1,64}")  # printable ASCII, no quote and no backslash
MAX_DEPTH = 3

Scalar = str | int | float | bool


@dataclass(frozen=True, slots=True)
class Scope:
    """Calls to one tool that satisfy every limit, value and trusted fact named here."""

    tool: str
    equals: dict[str, Scalar] = field(default_factory=dict)
    maximum: dict[str, float] = field(default_factory=dict)
    facts: dict[str, Scalar] = field(default_factory=dict)  # dotted path in context -> value

    @property
    def empty(self) -> bool:
        return not self.equals and not self.maximum and not self.facts

    def to_json(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "equals": dict(self.equals),
            "max": dict(self.maximum),
            "facts": dict(self.facts),
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Scope:
        return cls(
            tool=str(raw["tool"]),
            equals=dict(raw.get("equals") or {}),
            maximum={k: float(v) for k, v in (raw.get("max") or {}).items()},
            facts=dict(raw.get("facts") or {}),
        )


def _name(value: str) -> str:
    if not NAME.fullmatch(value):
        raise ValueError(f"{value[:40]!r} is not a plain name")
    return value


def _literal(value: Scalar) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("a number in a scope must be finite")
        return repr(value)
    if not SAFE_STRING.fullmatch(value):
        raise ValueError("a text in a scope must be short plain ASCII (no quote or backslash)")
    return f'"{value}"'


def _fact_path(path: str) -> list[str]:
    parts = path.split(".")
    if not 1 <= len(parts) <= MAX_DEPTH:
        raise ValueError(f"fact path {path[:40]!r} is empty or too deep")
    return [_name(p) for p in parts]


def scope_clause(scope: Scope, *, include_tool: bool) -> str:
    """CEL for "this call is inside the scope". Raises ValueError for anything unsafe."""
    if scope.empty:
        raise ValueError("a scope needs at least one limit, value or fact")
    parts: list[str] = []
    if include_tool:
        parts.append(f"call.tool == {_literal(scope.tool)}")
    for f in sorted(scope.maximum):
        arg = f"call.args.{_name(f)}"
        parts.append(f"has({arg}) && {arg} <= {_literal(float(scope.maximum[f]))}")
    for f in sorted(scope.equals):
        arg = f"call.args.{_name(f)}"
        parts.append(f"has({arg}) && {arg} == {_literal(scope.equals[f])}")
    for path in sorted(scope.facts):
        names = _fact_path(path)
        chain = [f"has(context.{'.'.join(names[: i + 1])})" for i in range(len(names))]
        leaf = f"context.{'.'.join(names)} == {_literal(scope.facts[path])}"
        parts.append(" && ".join([*chain, leaf]))
    return " && ".join(parts)


def _dig(context: dict[str, Any], path: str) -> Any:
    node: Any = context
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return _MISSING
        node = node[part]
    return node


_MISSING = object()


def scope_matches(scope: Scope, tool: str, args: dict[str, Any], context: dict[str, Any]) -> bool:
    """Python mirror of `scope_clause(scope, include_tool=True)` on one call."""
    if tool != scope.tool:
        return False
    for f, ceiling in scope.maximum.items():
        value = args.get(f)
        if isinstance(value, bool) or not isinstance(value, int | float):
            return False
        if not math.isfinite(value) or value > ceiling:
            return False
    for f, want in scope.equals.items():
        if f not in args or not _same(args[f], want):
            return False
    for path, want in scope.facts.items():
        got = _dig(context, path)
        if got is _MISSING or not _same(got, want):
            return False
    return True


def _usable_fact(value: Any) -> bool:
    if isinstance(value, bool):
        return True
    if isinstance(value, int | float):
        return math.isfinite(value)
    return isinstance(value, str) and SAFE_STRING.fullmatch(value) is not None


def fact_leaves(context: dict[str, Any]) -> dict[str, Scalar]:
    """Scalar leaves of a context as dotted paths, up to the depth a scope can name.

    Anything else (lists, deeper nesting, odd names, text that is not safe) is not a usable
    fact and is left out.
    """
    out: dict[str, Scalar] = {}

    def walk(node: dict[str, Any], prefix: list[str]) -> None:
        for key, value in node.items():
            if not isinstance(key, str) or not NAME.fullmatch(key) or len(prefix) >= MAX_DEPTH:
                continue
            path = [*prefix, key]
            if isinstance(value, dict):
                walk(value, path)
            elif _usable_fact(value):
                out[".".join(path)] = value

    walk(context, [])
    return out
