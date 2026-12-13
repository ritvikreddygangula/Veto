"""The limits an admin writes for a tool, and the checks that keep automation inside them.

A suggestion is only ever activated by itself when its scope pins every limited argument to an
allowed value or ceiling and the evidence under it is enough (D-052). Anything else waits.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from veto.learn.scope import NAME, SAFE_STRING, Scope
from veto.state.base import ShadowReport, Suggestion

_KEYS = {
    "equals", "ceilings", "min_feedback", "min_checks", "min_shadow_minutes", "watch_minutes",
    "min_watch_calls", "max_error_rate", "max_mix_shift",
}  # fmt: skip


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


def _whole(value: Any, name: str, low: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a whole number")
    if value < low:
        raise ValueError(f"{name} must be at least {low}")
    return value


def _rate(value: Any, name: str) -> float:
    number = _number(value, name)
    if not 0 <= number <= 1:
        raise ValueError(f"{name} must be between 0 and 1")
    return number


@dataclass(frozen=True, slots=True)
class AutoLimits:
    equals: dict[str, list[Any]] = field(default_factory=dict)
    ceilings: dict[str, float] = field(default_factory=dict)
    min_feedback: int = 5
    min_checks: int = 50
    min_shadow_minutes: int = 60
    watch_minutes: int = 120
    min_watch_calls: int = 20
    max_error_rate: float = 0.2
    max_mix_shift: float = 0.3

    @classmethod
    def parse(cls, raw: dict[str, Any]) -> AutoLimits:
        """Check a stored or submitted limits object. Raises ValueError saying what is wrong."""
        if not isinstance(raw, dict):
            raise ValueError("limits must be an object")
        unknown = sorted(set(raw) - _KEYS)
        if unknown:
            raise ValueError(f"unknown limit: {unknown[0][:40]}")
        equals: dict[str, list[Any]] = {}
        raw_equals = raw.get("equals", {})
        if not isinstance(raw_equals, dict):
            raise ValueError("equals must map an argument to a list of allowed values")
        for arg, values in raw_equals.items():
            if not isinstance(arg, str) or not NAME.fullmatch(arg):
                raise ValueError(f"{str(arg)[:40]!r} is not a plain argument name")
            if not isinstance(values, list) or not values:
                raise ValueError(f"equals.{arg} needs a non-empty list of values")
            for v in values:
                text_ok = isinstance(v, str) and SAFE_STRING.fullmatch(v) is not None
                number_ok = not isinstance(v, bool | str) and isinstance(v, int | float)
                if not (text_ok or number_ok or isinstance(v, bool)):
                    raise ValueError(f"equals.{arg} holds a value that cannot be used")
                if number_ok and not math.isfinite(v):
                    raise ValueError(f"equals.{arg} holds a value that cannot be used")
            equals[arg] = list(values)
        ceilings: dict[str, float] = {}
        raw_ceilings = raw.get("ceilings", {})
        if not isinstance(raw_ceilings, dict):
            raise ValueError("ceilings must map an argument to a number")
        for arg, value in raw_ceilings.items():
            if not isinstance(arg, str) or not NAME.fullmatch(arg):
                raise ValueError(f"{str(arg)[:40]!r} is not a plain argument name")
            number = _number(value, f"ceilings.{arg}")
            if number < 0:
                raise ValueError(f"ceilings.{arg} must not be negative")
            ceilings[arg] = number
        return cls(
            equals=equals,
            ceilings=ceilings,
            min_feedback=_whole(raw.get("min_feedback", 5), "min_feedback", 3),
            min_checks=_whole(raw.get("min_checks", 50), "min_checks", 1),
            min_shadow_minutes=_whole(raw.get("min_shadow_minutes", 60), "min_shadow_minutes", 0),
            watch_minutes=_whole(raw.get("watch_minutes", 120), "watch_minutes", 1),
            min_watch_calls=_whole(raw.get("min_watch_calls", 20), "min_watch_calls", 1),
            max_error_rate=_rate(raw.get("max_error_rate", 0.2), "max_error_rate"),
            max_mix_shift=_rate(raw.get("max_mix_shift", 0.3), "max_mix_shift"),
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "equals": {k: list(v) for k, v in self.equals.items()},
            "ceilings": dict(self.ceilings),
            "min_feedback": self.min_feedback,
            "min_checks": self.min_checks,
            "min_shadow_minutes": self.min_shadow_minutes,
            "watch_minutes": self.watch_minutes,
            "min_watch_calls": self.min_watch_calls,
            "max_error_rate": self.max_error_rate,
            "max_mix_shift": self.max_mix_shift,
        }


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return bool(a == b)


def scope_problems(limits: AutoLimits, s: Suggestion) -> list[str]:
    """Why a suggestion is outside the limits (empty when it is inside)."""
    problems: list[str] = []
    if s.template != "narrow":
        problems.append(f"only a narrow suggestion can activate by itself, not {s.template}")
    if not limits.equals and not limits.ceilings:
        problems.append("the limits bound nothing: name an argument in equals or ceilings")
    scope = Scope.from_json(s.scope)
    for arg, allowed in limits.equals.items():
        if arg not in scope.equals:
            problems.append(f"the scope does not pin {arg} to an allowed value")
        elif not any(_same(scope.equals[arg], a) for a in allowed):
            problems.append(f"{arg} is {scope.equals[arg]!r}, which is not an allowed value")
    for arg, ceiling in limits.ceilings.items():
        if arg not in scope.maximum:
            problems.append(f"the scope has no maximum for {arg}")
        elif scope.maximum[arg] > ceiling:
            problems.append(f"the maximum for {arg} is {scope.maximum[arg]:g}, above {ceiling:g}")
    return problems


def evidence_problems(
    limits: AutoLimits, s: Suggestion, rep: ShadowReport, now: datetime
) -> list[str]:
    """Why the evidence under a suggestion is not enough yet (empty when it is)."""
    problems: list[str] = []
    if len(s.feedback_ids) < limits.min_feedback:
        problems.append(f"{len(s.feedback_ids)} decisions, at least {limits.min_feedback} needed")
    if rep.checks < limits.min_checks:
        problems.append(f"{rep.checks} shadow checks, at least {limits.min_checks} needed")
    if rep.unexpected is None or rep.unexpected:
        problems.append(f"{rep.unexpected or 0} unexpected shadow disagreements")
    if rep.truncated:
        problems.append("too many shadow disagreements to read them all")
    if rep.first_at is None:
        problems.append("the shadow run has not seen a call yet")
    elif now - rep.first_at < timedelta(minutes=limits.min_shadow_minutes):
        problems.append(f"the shadow run is under {limits.min_shadow_minutes} minutes old")
    return problems
