from dataclasses import dataclass
from typing import Literal

Effect = Literal["block", "require_approval", "warn"]
OnError = Literal["violate", "ignore"]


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


@dataclass(frozen=True, slots=True)
class PolicySet:
    policies: tuple[Policy, ...]
    version: str
