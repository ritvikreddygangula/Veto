"""veto-guard: check AI agent tool calls against Veto policies before they run."""

from veto_guard.client import Decision, Fix, Run, Veto, Violation
from veto_guard.errors import (
    ApprovalRequired,
    VetoBlocked,
    VetoError,
    VetoRequestError,
    VetoUnavailable,
)
from veto_guard.tools import arun_tool_calls, protect, run_tool_calls

__all__ = [
    "ApprovalRequired",
    "Decision",
    "Fix",
    "Run",
    "Veto",
    "VetoBlocked",
    "VetoError",
    "VetoRequestError",
    "VetoUnavailable",
    "Violation",
    "arun_tool_calls",
    "protect",
    "run_tool_calls",
]
__version__ = "0.5.0"
