"""Exceptions raised by veto-guard. All of them subclass VetoError."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from veto_guard.client import Violation


class VetoError(Exception):
    """Base class for every veto-guard error."""


class _Denied(VetoError):
    verb = "denied"
    # What happened to the call and what the model should tell its user. {tool} is filled in.
    outcome = "Veto stopped {tool}, so it did not run."
    advice = "Tell the user it was stopped and why. Do not say it happened."
    # Used instead of `advice` when a rule gave a next step. None keeps `advice`.
    advice_with_fix: str | None = None

    def __init__(self, violations: list[Violation], call_id: str, tool: str | None = None) -> None:
        self.violations = list(violations)
        self.call_id = call_id
        self.tool = tool
        super().__init__(self._render())

    def for_model(self) -> str:
        """A plain explanation to return to the model as the tool result.

        It says which call was stopped, that it did not run, and Veto's reason, so the model
        can tell its user what happened instead of claiming the action went through. Policy
        and call ids are left out: they are in `violations` and `call_id` for your logs.
        """
        tool = f"the {self.tool} call" if self.tool else "this call"
        reasons = " ".join(_sentence(v.message) for v in self.violations) or "no reason given."
        steps = _next_steps(self.violations)
        advice = self.advice_with_fix if steps and self.advice_with_fix else self.advice
        parts = [f"{self.outcome.format(tool=tool)} Reason: {reasons}", *steps, advice]
        return " ".join(parts)

    def _render(self) -> str:
        reasons = "; ".join(f"{v.message} [{v.policy_id}]" for v in self.violations)
        return f"{self.verb} by Veto: {reasons or 'no reason given'} (call {self.call_id})"


class VetoBlocked(_Denied):
    """The call was blocked. Its str() is meant to go back to the model as the tool error."""

    verb = "blocked"
    outcome = "Veto blocked {tool}, so it did not run."
    advice = (
        "Tell the user this action was blocked and why. Do not say it happened, and do not "
        "retry the same call."
    )
    advice_with_fix = (
        "Do not say it happened. Take the next step, then try again. If you cannot, tell the "
        "user this action was blocked and why."
    )


class ApprovalRequired(_Denied):
    """The call needs a human's approval before it can run."""

    verb = "approval required"
    outcome = "Veto is holding {tool} for human approval, so it has not run."
    advice = (
        "Tell the user it needs a person's approval and why. Do not say it happened, and do "
        "not retry it."
    )

    def __init__(
        self,
        violations: list[Violation],
        call_id: str,
        tool: str | None = None,
        waited: float | None = None,
    ) -> None:
        self.waited = waited
        if waited is not None:
            self.outcome = (
                f"Veto is still waiting for a person to approve {{tool}} after {waited:g} "
                "seconds, so it has not run."
            )
        super().__init__(violations, call_id, tool)

    def _render(self) -> str:
        reasons = "; ".join(f"{v.message} [{v.policy_id}]" for v in self.violations)
        return f"approval required by Veto: {reasons or 'no reason given'} (call {self.call_id})"


def _next_steps(violations: list[Violation]) -> list[str]:
    """One "Next step: ..." sentence per distinct fix, in the order the rules fired."""
    out: list[str] = []
    for v in violations:
        if v.fix is None:
            continue
        pieces = [f"call {v.fix.tool}." if v.fix.tool else "", v.fix.hint]
        text = "Next step: " + " ".join(p for p in pieces if p)
        if text not in out:
            out.append(text)
    return out


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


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
