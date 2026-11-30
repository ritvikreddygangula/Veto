"""Exceptions raised by veto-guard. All of them subclass VetoError."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from veto_guard.client import Violation


class VetoError(Exception):
    """Base class for every veto-guard error."""


class _Denied(VetoError):
    verb = "denied"

    def __init__(self, violations: list[Violation], call_id: str) -> None:
        self.violations = list(violations)
        self.call_id = call_id
        super().__init__(self._render())

    def _render(self) -> str:
        reasons = "; ".join(f"{v.message} [{v.policy_id}]" for v in self.violations)
        return f"{self.verb} by Veto: {reasons or 'no reason given'} (call {self.call_id})"


class VetoBlocked(_Denied):
    """The call was blocked. Its str() is meant to go back to the model as the tool error."""

    verb = "blocked"


class ApprovalRequired(_Denied):
    """The call needs a human's approval before it can run."""

    verb = "approval required"

    def _render(self) -> str:
        reasons = "; ".join(f"{v.message} [{v.policy_id}]" for v in self.violations)
        return f"approval required by Veto: {reasons or 'no reason given'} (call {self.call_id})"


class VetoUnavailable(VetoError):
    """Veto could not be reached, timed out, failed, or gave an unusable answer."""


class VetoRequestError(VetoError):
    """Veto refused the request itself (4xx), or the SDK could not encode it.

    This is a deterministic refusal, so it is raised in both fail modes.
    """

    def __init__(self, status: int | None, code: str, message: str) -> None:
        self.status = status
        self.code = code
        super().__init__(f"{code}: {message}" if status is None else f"{status} {code}: {message}")
