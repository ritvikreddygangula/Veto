"""The store contract shared by the memory and Postgres stores (spec section 11)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from veto.engine import Attempt, Decision, HistoryEntry, RunState, Violation
from veto.feedback import FeedbackEntry, FeedbackRecord

# Statuses of calls that may have run. A denied or still-pending call never did.
HISTORY_STATUSES = frozenset({"allowed", "approved", "succeeded", "failed"})
_STATUS_FOR = {"block": "blocked", "require_approval": "pending_approval", "allow": "allowed"}


class StoreError(Exception):
    """Base for store failures the API maps to HTTP errors."""


class NotFoundError(StoreError):
    """The run or call does not exist."""


class ConflictError(StoreError):
    """The request conflicts with what is stored. The message says why."""


@dataclass(frozen=True, slots=True)
class CheckInput:
    run_id: str
    agent_id: str
    tool: str
    args: dict[str, Any]
    idempotency_key: str | None


@dataclass(frozen=True, slots=True)
class Decided:
    """What the API's decide callback returns to the store."""

    decision: Decision
    latency_us: int


@dataclass(frozen=True, slots=True)
class CallRecord:
    call_id: str
    run_id: str
    seq: int
    tool: str
    args: dict[str, Any]
    decision: str
    violations: list[Violation]
    policy_version: str
    status: str
    result: dict[str, Any]
    idempotency_key: str | None
    latency_us: int
    created_at: datetime
    reported_at: datetime | None
    reviewer: str | None = None
    review_reason: str | None = None
    reviewed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class RunView:
    run_id: str
    agent_id: str
    started_at: datetime
    calls: list[CallRecord]


Decide = Callable[[RunState], Decided]
Outcome = Literal["approved", "denied"]


class Store(Protocol):
    async def open(self) -> None:
        """Get ready to serve (connect, migrate). Called once, inside the server's event loop."""
        ...

    async def check(self, inp: CheckInput, decide: Decide) -> tuple[CallRecord, bool]:
        """Run decide with exclusive access to the run and append its record.

        Creates the run on first use. On an idempotency hit, returns the stored
        record and True without calling decide.
        """
        ...

    async def report_result(self, call_id: str, status: str, result: dict[str, Any]) -> None: ...

    async def decide_approval(
        self,
        call_id: str,
        outcome: Outcome,
        reviewer: str,
        reason: str,
        feedback: FeedbackEntry | None = None,
    ) -> CallRecord:
        """Approve or deny a call held for approval, and keep `feedback` with the decision.

        Raises NotFoundError for an unknown call and ConflictError unless the call is still
        pending approval, so of two admins deciding at once exactly one wins and exactly one
        feedback row exists. The status change and the row happen together or not at all.
        The HTTP API always passes feedback; None writes no row.
        """
        ...

    async def list_feedback(
        self, *, tool: str | None = None, scope: str | None = None, limit: int = 100
    ) -> list[FeedbackRecord]:
        """Stored decisions, newest first (ties by feedback id), optionally by tool and scope."""
        ...

    async def purge_feedback(self, before: datetime) -> int:
        """Delete feedback created before `before`; return how many rows. Calls are untouched."""
        ...

    async def list_pending(self, limit: int = 100) -> list[CallRecord]:
        """Calls waiting for approval in every run, oldest first."""
        ...

    async def get_call(self, call_id: str) -> CallRecord: ...

    async def list_calls(self, limit: int = 100_000) -> list[CallRecord]:
        """Every stored call in every run, oldest first (ties by call id), at most `limit`."""
        ...

    async def get_run(self, run_id: str) -> RunView: ...

    async def ping(self) -> None: ...

    async def close(self) -> None: ...


def json_equal(a: Any, b: Any) -> bool:
    """Equality as JSON sees it: true and 1 differ, 1 and 1.0 match, key order is ignored.

    Matches Postgres jsonb equality, so both stores agree on idempotency conflicts.
    """
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, int | float) and isinstance(b, int | float):
        return a == b
    if isinstance(a, dict):
        return (
            isinstance(b, dict) and a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
        )
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(map(json_equal, a, b))
    return type(a) is type(b) and a == b


def utc_now() -> datetime:
    return datetime.now(UTC)


def status_for(decision: str) -> str:
    """The call status a decision starts in (spec section 10)."""
    return _STATUS_FOR[decision]


def run_state_from(view: RunView) -> RunState:
    """Build what the engine sees: history holds calls that may have run, attempts hold all."""
    calls = sorted(view.calls, key=lambda c: c.seq)
    return RunState(
        run_id=view.run_id,
        started_at=view.started_at,
        history=[
            HistoryEntry(c.call_id, c.tool, c.args, c.status, c.result, c.created_at)
            for c in calls
            if c.status in HISTORY_STATUSES
        ],
        attempts=[Attempt(c.tool, c.args, c.decision, c.created_at) for c in calls],
    )


def check_reportable(decision: str, status: str) -> None:
    """Raise ConflictError unless a result may be reported for a call in this state.

    An allowed call can report once. A held call can report only after a person approved it.
    """
    if status in ("allowed", "approved"):
        return
    if decision == "block" or status in ("pending_approval", "denied"):
        raise ConflictError("call was not allowed")
    raise ConflictError("result already reported")


def check_pending(status: str) -> None:
    if status != "pending_approval":
        raise ConflictError("call is not pending approval")
