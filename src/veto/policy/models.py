from dataclasses import dataclass
from typing import Literal

Effect = Literal["block", "require_approval", "warn"]
OnError = Literal["violate", "ignore"]


@dataclass(frozen=True, slots=True)
class Fix:
    """What to tell an agent that was stopped by this rule: a tool to call first, and/or a hint."""

    tool: str = ""
    hint: str = ""

    def as_dict(self) -> dict[str, str]:
        return {k: v for k, v in (("tool", self.tool), ("hint", self.hint)) if v}


@dataclass(frozen=True, slots=True)
class Policy:
    id: str
    description: str
    tools: tuple[str, ...]
    effect: Effect
    violation: str
    message: str
    on_error: OnError
    source: str
    locked: bool = False  # a learner may never change or remove it (D-037)
    fix: Fix | None = None


@dataclass(frozen=True, slots=True)
class PolicySet:
    policies: tuple[Policy, ...]
    version: str
