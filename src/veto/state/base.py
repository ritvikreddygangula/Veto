"""The store contract shared by the memory and Postgres stores (spec section 11)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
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
    context: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Decided:
    """What the API's decide callback returns to the store."""

    decision: Decision
    latency_us: int
    # What the rules said when observe mode let the call through anyway (D-055).
    observed: str | None = None


@dataclass(frozen=True, slots=True)
class ShadowResult:
    """What the shadow candidate decided for one call. It never changed the answer (D-044)."""

    version: str
    decision: str
    violations: list[Violation]


@dataclass(frozen=True, slots=True)
class ShadowSample:
    """One call where the candidate and the active rules decided differently."""

    call_id: str
    run_id: str
    tool: str
    active_decision: str
    candidate_decision: str
    active_rules: list[str]
    candidate_rules: list[str]
    at: datetime


@dataclass(frozen=True, slots=True)
class ShadowReport:
    """What one candidate version decided differently (D-045). `by_rule` and `by_change` are
    counted over the disagreements that were read; `truncated` says more existed."""

    version: str
    checks: int
    disagreements: int
    by_rule: dict[str, int]
    by_change: dict[str, int]
    first_at: datetime | None
    last_at: datetime | None
    samples: list[ShadowSample]
    truncated: bool
    # Disagreements a caller's predicate called unexpected (D-050); None without a predicate.
    unexpected: int | None = None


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
    context: dict[str, Any] = field(default_factory=dict)
    shadow: ShadowResult | None = None
    observed_decision: str | None = None


@dataclass(frozen=True, slots=True)
class PolicyVersion:
    """One published rule set. Never edited: `content` is the canonical YAML (D-037)."""

    version: str
    content: str
    author: str
    parent: str | None  # the version that was active when this one was first published
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Activation:
    version: str
    previous: str | None
    actor: str
    at: datetime


@dataclass(frozen=True, slots=True)
class ShadowCandidate:
    """One row of the candidate slot. `version` is None when the slot was cleared (D-043)."""

    version: str | None
    actor: str
    at: datetime


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A proposed rule change waiting for a person (D-047). `content` is the whole candidate
    rule set; `candidate_version` is the version the server computed for it."""

    id: str
    status: Literal["proposed", "accepted", "rejected"]
    template: str
    tool: str
    rule_id: str
    base_version: str
    candidate_version: str
    content: str
    scope: dict[str, Any]
    reason: str
    feedback_ids: list[str]
    gates: dict[str, Any]
    author: str
    created_at: datetime
    decided_by: str | None = None
    decided_at: datetime | None = None
    decision_reason: str | None = None
    accepted_version: str | None = None


@dataclass(frozen=True, slots=True)
class AutoSetting:
    """How much one tool may change by itself, and the limits that apply (D-051)."""

    tool: str
    mode: Literal["manual", "suggest", "bounded"]
    limits: dict[str, Any]
    updated_by: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class AutoActivation:
    """One automatic activation and what was known when it happened (D-053)."""

    id: str
    tool: str
    suggestion_id: str
    version: str
    previous: str
    diff: list[dict[str, Any]]
    evidence: dict[str, Any]
    gates: dict[str, Any]
    authority: dict[str, Any]
    activated_at: datetime
    watch_until: datetime
    status: Literal["watching", "confirmed", "rolled_back", "superseded"]
    closed_at: datetime | None = None
    close_reason: str | None = None
    outcome: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CallStats:
    """Counts over a window of calls to one tool. `reported` is results with a final status."""

    total: int
    by_decision: dict[str, int]
    reported: int
    failed: int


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

    async def search_calls(
        self,
        *,
        tool: str | None = None,
        decision: str | None = None,
        status: str | None = None,
        run_id: str | None = None,
        before: str | None = None,
        limit: int = 50,
    ) -> list[CallRecord]:
        """Calls newest first (by call id, which sorts by time), filtered by the given fields.

        `before` is a call id: only older calls are returned, so a page's last id is the next
        cursor. At most `limit`.
        """
        ...

    async def calls_for_user(
        self,
        user_id: str,
        since: datetime,
        exclude_call_id: str | None = None,
        limit: int = 50,
    ) -> list[CallRecord]:
        """Calls whose trusted context.user_id is exactly `user_id` (a string), made at or after
        `since`, newest first, at most `limit`, without `exclude_call_id`."""
        ...

    async def publish_policy(self, pv: PolicyVersion, expected_active: str | None) -> PolicyVersion:
        """Store `pv` if its id is new and make it the active version, in one step.

        Only if the active version is `expected_active` (None: nothing active yet), else
        ConflictError. If `pv` is already the active version nothing is written. An id that
        already exists keeps its original row. The store sets `parent` and `created_at`
        itself; whatever `pv` carries there is ignored. Returns the stored row.
        """
        ...

    async def activate_policy(
        self, version: str, expected_active: str | None, actor: str
    ) -> PolicyVersion:
        """Make a stored version active. NotFoundError if unknown; ConflictError if
        `expected_active` is given and is not the active version; a no-op if it is active."""
        ...

    async def get_active_policy(self) -> PolicyVersion | None: ...

    async def get_policy_version(self, version: str) -> PolicyVersion: ...

    async def list_policy_versions(self, limit: int = 100) -> list[PolicyVersion]:
        """Newest first, ties by version id."""
        ...

    async def list_activations(self, limit: int = 100) -> list[Activation]:
        """Newest first."""
        ...

    async def set_shadow_candidate(self, version: str | None, actor: str) -> ShadowCandidate:
        """Make a stored version the shadow candidate, or clear the slot with None.
        NotFoundError if the version is unknown."""
        ...

    async def get_shadow_candidate(self) -> ShadowCandidate | None:
        """The newest slot row, or None if the slot was never touched."""
        ...

    async def record_shadow(self, call_id: str, result: ShadowResult) -> None:
        """Keep what the candidate decided for a call. The first result wins; the call's own
        decision is untouched. NotFoundError for an unknown call."""
        ...

    async def shadow_report(
        self,
        version: str,
        limit: int = 50,
        expected: Callable[[CallRecord], bool] | None = None,
    ) -> ShadowReport:
        """What candidate `version` decided differently, from the calls it was run on.

        With `expected`, `unexpected` counts the disagreements it rejects."""
        ...

    async def put_policy_version(self, pv: PolicyVersion) -> PolicyVersion:
        """Store a version without activating it. An existing id keeps its original row."""
        ...

    async def add_suggestion(self, s: Suggestion) -> Suggestion:
        """Store a proposed suggestion; the store sets `id` and `created_at`. ConflictError if
        one with the same `candidate_version` exists, in any status."""
        ...

    async def get_suggestion(self, suggestion_id: str) -> Suggestion: ...

    async def list_suggestions(
        self, status: str | None = None, limit: int = 100
    ) -> list[Suggestion]:
        """Newest first, optionally one status."""
        ...

    async def decide_suggestion(
        self,
        suggestion_id: str,
        status: Literal["accepted", "rejected"],
        reviewer: str,
        reason: str,
        accepted_version: str | None = None,
    ) -> Suggestion:
        """Close a proposed suggestion. NotFoundError if unknown; ConflictError unless proposed."""
        ...

    async def set_auto_setting(self, s: AutoSetting) -> AutoSetting:
        """Store a tool's mode and limits, replacing any earlier setting (the store sets
        `updated_at`)."""
        ...

    async def get_auto_setting(self, tool: str) -> AutoSetting | None: ...

    async def list_auto_settings(self) -> list[AutoSetting]:
        """Every stored setting, ordered by tool."""
        ...

    async def add_auto_activation(self, a: AutoActivation) -> AutoActivation:
        """Store a watching activation; the store sets `id`. ConflictError if the version
        already has one."""
        ...

    async def get_auto_activation(self, activation_id: str) -> AutoActivation: ...

    async def list_auto_activations(
        self, tool: str | None = None, status: str | None = None, limit: int = 100
    ) -> list[AutoActivation]:
        """Newest first, optionally one tool and one status."""
        ...

    async def close_auto_activation(
        self,
        activation_id: str,
        status: Literal["confirmed", "rolled_back", "superseded"],
        reason: str,
        outcome: dict[str, Any],
        at: datetime,
    ) -> AutoActivation:
        """Close a watching activation once. NotFoundError if unknown; ConflictError unless
        it is still watching, so of two servers closing it exactly one wins."""
        ...

    async def call_stats(
        self, tool: str, start: datetime, end: datetime, version: str | None = None
    ) -> CallStats:
        """Calls to `tool` with start <= created_at < end, optionally decided by `version`."""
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
