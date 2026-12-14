"""Plain data types for the engine. No I/O. Field names follow spec section 11."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class Call:
    run_id: str
    agent_id: str
    tool: str
    args: dict[str, Any]
    # Facts from the customer's backend, not the agent (D-041). Empty when none were given.
    context: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    call_id: str
    tool: str
    args: dict[str, Any]
    status: str
    result: dict[str, Any]
    at: datetime


@dataclass(frozen=True, slots=True)
class Attempt:
    tool: str
    args: dict[str, Any]
    decision: str
    at: datetime


@dataclass(frozen=True, slots=True)
class RunState:
    run_id: str
    started_at: datetime
    history: list[HistoryEntry]
    attempts: list[Attempt]


@dataclass(frozen=True, slots=True)
class Violation:
    policy_id: str
    effect: str
    message: str
    error: bool
    fix: dict[str, str] | None = None  # the rule's next step for the agent, if it has one


@dataclass(frozen=True, slots=True)
class Decision:
    decision: str
    violations: list[Violation]
    policy_version: str
