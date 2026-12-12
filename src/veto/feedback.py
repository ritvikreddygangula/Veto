"""What an admin's decision means, and the redacted record kept of it (D-034 to D-036)."""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

Scope = Literal["this_call", "category", "suggest"]
SCOPES: tuple[Scope, ...] = ("this_call", "category", "suggest")

MAX_ENTRIES = 10
MAX_TEXT = 200
MAX_AGENT = 128
MAX_CEILING = 1e15
MAX_PATH = 200
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_KEYS = {"arg_max", "arg_equals", "agent_id"}

Scalar = str | int | float | bool


@dataclass(frozen=True, slots=True)
class Conditions:
    """The category an admin means: the call's own tool, plus these limits."""

    arg_max: dict[str, float]
    arg_equals: dict[str, Scalar]
    agent_id: str | None

    @property
    def empty(self) -> bool:
        return not self.arg_max and not self.arg_equals and self.agent_id is None

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.arg_max:
            out["arg_max"] = dict(self.arg_max)
        if self.arg_equals:
            out["arg_equals"] = dict(self.arg_equals)
        if self.agent_id is not None:
            out["agent_id"] = self.agent_id
        return out


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _names(raw: Any, what: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"{what} must be an object of argument name to value")
    if len(raw) > MAX_ENTRIES:
        raise ValueError(f"{what} may name at most {MAX_ENTRIES} arguments")
    for name in raw:
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise ValueError(f"{what}: {str(name)[:40]!r} is not a plain argument name")
    return raw


def parse_conditions(raw: object) -> Conditions:
    """Check the conditions an admin sent. Raises ValueError saying what is wrong."""
    if not isinstance(raw, dict):
        raise ValueError("conditions must be an object")
    unknown = sorted(str(k) for k in set(raw) - _KEYS)
    if unknown:
        raise ValueError(f"unknown condition(s): {', '.join(unknown)}")
    arg_max: dict[str, float] = {}
    for name, value in _names(raw.get("arg_max", {}), "arg_max").items():
        if not _is_number(value) or not math.isfinite(value) or abs(value) > MAX_CEILING:
            raise ValueError(f"arg_max.{name} must be a finite number")
        arg_max[name] = float(value)
    arg_equals: dict[str, Scalar] = {}
    for name, value in _names(raw.get("arg_equals", {}), "arg_equals").items():
        ok = isinstance(value, str | bool) or (_is_number(value) and math.isfinite(value))
        if not ok or (isinstance(value, str) and len(value) > MAX_TEXT):
            raise ValueError(f"arg_equals.{name} must be a short string, a number or a boolean")
        arg_equals[name] = value
    agent = raw.get("agent_id")
    if agent is not None and (not isinstance(agent, str) or not 1 <= len(agent) <= MAX_AGENT):
        raise ValueError(f"agent_id must be a string of 1 to {MAX_AGENT} characters")
    return Conditions(arg_max, arg_equals, agent)


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if _is_number(a) and _is_number(b):
        return bool(a == b)
    return type(a) is type(b) and a == b


def conditions_hold(c: Conditions, args: dict[str, Any], agent_id: str) -> str | None:
    """None if the call is inside the conditions, else a sentence saying which one it breaks."""
    for name, ceiling in c.arg_max.items():
        value = args.get(name)
        if (
            not isinstance(value, int | float)
            or isinstance(value, bool)
            or not math.isfinite(value)
        ):
            return f"the call has no numeric {name}, so it is not under the {name} ceiling"
        if value > ceiling:
            return f"the call's {name} ({value}) is above the ceiling {ceiling:g}"
    for name, wanted in c.arg_equals.items():
        if name not in args or not _same(args[name], wanted):
            return f"the call's {name} is not {wanted!r}"
    if c.agent_id is not None and c.agent_id != agent_id:
        return f"the call was made by another agent, not {c.agent_id!r}"
    return None


def parse_redact_paths(text: str | None) -> tuple[str, ...]:
    """`card.number, customer.email` into paths. Raises ValueError for a malformed one."""
    paths: list[str] = []
    for part in (text or "").split(","):
        path = part.strip()
        if not path:
            continue
        if len(path) > MAX_PATH or any(not seg for seg in path.split(".")):
            raise ValueError(f"redact path {path[:40]!r} is not a dotted list of names")
        paths.append(path)
    return tuple(paths)


def _drop(node: Any, parts: Sequence[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _drop(item, parts)
    elif isinstance(node, dict) and parts[0] in node:
        if len(parts) == 1:
            del node[parts[0]]
        else:
            _drop(node[parts[0]], parts[1:])


_CONTEXT_PREFIX = "context."


def redact_args(args: dict[str, Any], paths: Sequence[str]) -> dict[str, Any]:
    """A copy of args without the keys at these dotted paths (through lists, every element).

    Paths that start with `context.` name the trusted context, not the args (D-042).
    """
    out = copy.deepcopy(args)
    for path in paths:
        if not path.startswith(_CONTEXT_PREFIX):
            _drop(out, path.split("."))
    return out


def redact_context(context: dict[str, Any], paths: Sequence[str]) -> dict[str, Any]:
    """A copy of the trusted context without the keys at the `context.` paths."""
    out = copy.deepcopy(context)
    for path in paths:
        if path.startswith(_CONTEXT_PREFIX):
            _drop(out, path[len(_CONTEXT_PREFIX) :].split("."))
    return out


@dataclass(frozen=True, slots=True)
class FeedbackEntry:
    """One decision, ready to store. `args` are already redacted."""

    call_id: str
    run_id: str
    agent_id: str
    tool: str
    args: dict[str, Any]
    policy_version: str
    violations: list[dict[str, Any]]
    outcome: Literal["approved", "denied"]
    reviewer: str
    reason: str
    scope: Scope
    conditions: Conditions
    context: dict[str, Any] = field(default_factory=dict)

    @property
    def learnable(self) -> bool:
        """A one-time exception is never a lesson."""
        return self.scope != "this_call"


@dataclass(frozen=True, slots=True)
class FeedbackRecord:
    feedback_id: str
    created_at: datetime
    entry: FeedbackEntry
