"""The @run.guard decorator: check before the tool runs, report after."""

from __future__ import annotations

import asyncio
import functools
import inspect
import logging
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol

from veto_guard._json import encode_args, shape_result
from veto_guard.errors import ApprovalRequired, VetoBlocked, VetoUnavailable

if TYPE_CHECKING:
    from veto_guard.client import Decision, Run

log = logging.getLogger("veto_guard")
POLL_INTERVAL = 0.5
TOOL_NAME = re.compile(r"[A-Za-z0-9_.:-]{1,128}")


class GuardDecorator(Protocol):
    def __call__[**P, R](self, fn: Callable[P, R], /) -> Callable[P, R]: ...


def make_guard(
    run: Run,
    tool: str | None,
    wait_for_approval: float | None = None,
    on_pending: Callable[[str, str], None] | None = None,
) -> GuardDecorator:
    def decorate[**P, R](fn: Callable[P, R], /) -> Callable[P, R]:
        if inspect.isasyncgenfunction(fn):
            raise TypeError("cannot guard an async generator function; return a list instead")
        if inspect.isgeneratorfunction(fn):
            # The body would run after the report, so failures during iteration go unseen.
            raise TypeError("cannot guard a generator function; return a list instead")
        name = tool if tool is not None else getattr(fn, "__name__", "")
        if not TOOL_NAME.fullmatch(name):
            raise ValueError(
                f"tool name {name!r} must match ^[A-Za-z0-9_.:-]{{1,128}}$; pass tool=..."
            )
        sig = inspect.signature(fn)

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def guarded_async(*args: P.args, **kwargs: P.kwargs) -> Any:
                payload = encode_args(sig, args, kwargs)
                # The client is blocking, so its calls run in a thread and the loop stays free.
                decision = await asyncio.to_thread(
                    _gate, run, name, payload, wait_for_approval, on_pending
                )
                if decision is None:
                    return await fn(*args, **kwargs)
                try:
                    value = await fn(*args, **kwargs)
                except asyncio.CancelledError:
                    _report(run, decision.call_id, "failed", {"error": "CancelledError"})
                    raise
                except Exception as exc:
                    _report(run, decision.call_id, "failed", {"error": type(exc).__name__})
                    raise
                await asyncio.to_thread(
                    _report, run, decision.call_id, "succeeded", shape_result(value)
                )
                return value

            return guarded_async  # type: ignore[return-value]

        @functools.wraps(fn)
        def guarded(*args: P.args, **kwargs: P.kwargs) -> R:
            payload = encode_args(sig, args, kwargs)
            decision = _gate(run, name, payload, wait_for_approval, on_pending)
            if decision is None:
                return fn(*args, **kwargs)
            try:
                value = fn(*args, **kwargs)
            except Exception as exc:
                _report(run, decision.call_id, "failed", {"error": type(exc).__name__})
                raise
            _report(run, decision.call_id, "succeeded", shape_result(value))
            return value

        return guarded

    return decorate


def _gate(
    run: Run,
    name: str,
    payload: dict[str, Any],
    wait_for_approval: float | None,
    on_pending: Callable[[str, str], None] | None,
) -> Decision | None:
    """Check a call and settle holds. Returns the decision when the tool may run, or None
    when Veto was unreachable and fail_mode is "open" (run unchecked, report nothing)."""
    try:
        decision = run.check(name, payload)
    except VetoUnavailable as exc:
        if run.veto.fail_mode != "open":
            raise
        log.warning("Veto unavailable, running %s unchecked (fail_mode=open): %s", name, exc)
        return None
    if decision.observed:
        reasons = " ".join(v.message for v in decision.violations)
        log.warning(
            "%s would have been %s (observe mode): %s",
            name,
            "blocked" if decision.observed == "block" else "held for approval",
            reasons or "no reason given",
        )
    if decision.decision == "block":
        raise VetoBlocked(decision.violations, decision.call_id, name)
    if decision.decision == "require_approval":
        if wait_for_approval is None:
            raise ApprovalRequired(decision.violations, decision.call_id, name)
        _await_approval(run, decision, name, wait_for_approval, on_pending)
    return decision


def _await_approval(
    run: Run,
    decision: Decision,
    tool: str,
    wait: float,
    on_pending: Callable[[str, str], None] | None,
) -> None:
    """Return if a person approved the held call; otherwise raise and leave the tool unrun."""
    if on_pending is not None:
        try:
            on_pending(decision.call_id, tool)
        except Exception as exc:  # a broken display must not decide the call
            log.warning("on_pending failed for call %s: %s", decision.call_id, exc)
    status, reason = run._wait(decision.call_id, wait, POLL_INTERVAL)
    if status == "approved":
        return
    if status == "denied":
        said = (
            f"A reviewer denied this call: {reason}" if reason else "A reviewer denied this call."
        )
        from veto_guard.client import Violation  # client imports this module

        denied = Violation("human_review", "block", said, False)
        raise VetoBlocked([denied], decision.call_id, tool)
    raise ApprovalRequired(decision.violations, decision.call_id, tool, waited=wait)


def _report(run: Run, call_id: str, status: Any, result: dict[str, Any]) -> None:
    """Report a call's outcome. A failure here is logged and never reaches the caller."""
    try:
        run.report(call_id, status, result)
    except Exception as exc:
        log.warning("could not report %s for call %s: %s", status, call_id, exc)
