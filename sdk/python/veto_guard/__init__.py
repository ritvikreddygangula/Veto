"""veto-guard: check AI agent tool calls against Veto policies before they run."""

from veto_guard.client import Decision, Run, Veto, Violation
from veto_guard.errors import (
    ApprovalRequired,
    VetoBlocked,
    VetoError,
    VetoRequestError,
    VetoUnavailable,
)

__all__ = [
    "ApprovalRequired",
    "Decision",
    "Run",
    "Veto",
    "VetoBlocked",
    "VetoError",
    "VetoRequestError",
    "VetoUnavailable",
    "Violation",
]
__version__ = "0.1.0"
