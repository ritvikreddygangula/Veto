"""The promoter: one pass activates what is inside the limits and judges what it activated.

It uses the same publish path and the same shadow rule as a human accept (D-050), so it can do
nothing a person could not, and a pass never raises: a failure becomes an `error` outcome and a
log line without arguments or secrets. Every write two servers could race on is a compare and
set, so a second server running the same pass changes nothing (D-051 to D-054).
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from veto.api.models import rfc3339
from veto.api.runtime import PolicyRuntime, PublishError
from veto.api.suggestions import expected_change
from veto.auto.limits import AutoLimits, evidence_problems, scope_problems
from veto.auto.watch import judge
from veto.policy import PolicySet, parse_policies
from veto.policy.diff import diff_policies
from veto.state.base import (
    AutoActivation,
    AutoSetting,
    ConflictError,
    Store,
    Suggestion,
    utc_now,
)

log = logging.getLogger("veto.auto")

Notify = Callable[[dict[str, Any]], Awaitable[None]]
_EPS = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True)
class Outcome:
    kind: str  # activated waiting outside_limits watching confirmed rolled_back superseded error
    tool: str
    detail: str
    ref: str | None = None


class AutoPromoter:
    def __init__(
        self,
        runtime: PolicyRuntime,
        store: Store,
        *,
        clock: Callable[[], datetime] = utc_now,
        notify: Notify | None = None,
    ) -> None:
        self._runtime = runtime
        self._store = store
        self._clock = clock
        self._notify = notify

    async def run(self, act: bool = True) -> list[Outcome]:
        """One pass. With act=False nothing is written and the outcomes say what would be."""
        try:
            await self._runtime.sync()
            return [*await self._watch(act), *await self._promote(act)]
        except Exception as exc:
            log.warning("automatic pass failed (%s)", type(exc).__name__)
            return [Outcome("error", "", type(exc).__name__)]

    async def _emit(self, event: dict[str, Any]) -> None:
        if self._notify is None:
            return
        try:
            await self._notify(event)
        except Exception as exc:  # a webhook must never undo or stop an activation
            log.warning("automatic notification failed (%s)", type(exc).__name__)

    # --- watching -----------------------------------------------------------------------

    async def _watch(self, act: bool) -> list[Outcome]:
        out: list[Outcome] = []
        for a in await self._store.list_auto_activations(status="watching", limit=500):
            try:
                out.append(await self._watch_one(a, act))
            except Exception as exc:
                log.warning("watching %s failed (%s)", a.tool, type(exc).__name__)
                out.append(Outcome("error", a.tool, type(exc).__name__, a.id))
        return out

    async def _close(
        self, a: AutoActivation, status: Any, reason: str, outcome: dict[str, Any]
    ) -> bool:
        try:
            await self._store.close_auto_activation(a.id, status, reason, outcome, self._clock())
        except ConflictError:
            return False  # another server closed it first
        return True

    async def _watch_one(self, a: AutoActivation, act: bool) -> Outcome:
        if self._runtime.engine.policy_version != a.version:
            reason = "a person changed the rules; nothing was rolled back"
            if act:
                await self._close(a, "superseded", reason, {})
            return Outcome("superseded", a.tool, reason, a.id)
        limits = AutoLimits.parse(a.authority["limits"])  # the limits it was activated under
        now = self._clock()
        window = timedelta(minutes=limits.watch_minutes)
        end = min(now, a.watch_until) + _EPS
        after = await self._store.call_stats(a.tool, a.activated_at, end, a.version)
        before = await self._store.call_stats(
            a.tool, a.activated_at - window, a.activated_at, a.previous
        )
        verdict = judge(before, after, limits)
        numbers = {**verdict.numbers, "judged": verdict.judged}
        if verdict.trouble is not None:
            if not act:
                return Outcome("watching", a.tool, f"would roll back: {verdict.trouble}", a.id)
            return await self._roll_back(a, verdict.trouble, numbers)
        if now >= a.watch_until:
            note = "watched to the end" if verdict.judged else "too few calls to judge"
            if act:
                await self._close(a, "confirmed", note, numbers)
            return Outcome("confirmed", a.tool, note, a.id)
        return Outcome("watching", a.tool, f"{after.total} calls so far, no trouble", a.id)

    async def _roll_back(self, a: AutoActivation, trouble: str, numbers: dict[str, Any]) -> Outcome:
        try:
            await self._runtime.activate(a.previous, a.version, "auto")
        except ConflictError:
            reason = "the rules changed while rolling back; nothing was overwritten"
            await self._close(a, "superseded", reason, numbers)
            return Outcome("superseded", a.tool, reason, a.id)
        if not await self._close(a, "rolled_back", trouble, numbers):
            return Outcome("rolled_back", a.tool, trouble, a.id)  # another server did the same
        current = await self._store.get_auto_setting(a.tool)
        limits = {} if current is None else current.limits
        await self._store.set_auto_setting(
            AutoSetting(a.tool, "suggest", limits, "auto", self._clock())
        )
        await self._emit(
            {
                "event": "auto_rolled_back",
                "tool": a.tool,
                "version": a.version,
                "previous": a.previous,
                "suggestion": a.suggestion_id,
                "reason": trouble,
                "numbers": numbers,
            }
        )
        return Outcome("rolled_back", a.tool, trouble, a.id)

    # --- promoting ----------------------------------------------------------------------

    async def _promote(self, act: bool) -> list[Outcome]:
        bounded = {s.tool: s for s in await self._store.list_auto_settings() if s.mode == "bounded"}
        if not bounded:
            return []
        watching = {a.tool for a in await self._store.list_auto_activations(status="watching")}
        proposed = [
            s for s in reversed(await self._store.list_suggestions("proposed", 500))
            if s.tool in bounded
        ]  # fmt: skip
        out: list[Outcome] = []
        busy: set[str] = set()  # tools that already did something this pass
        for s in proposed:
            if s.tool in busy:
                continue
            try:
                outcome = await self._consider(s, bounded[s.tool], s.tool in watching, act)
            except Exception as exc:
                log.warning("considering a suggestion failed (%s)", type(exc).__name__)
                outcome = Outcome("error", s.tool, type(exc).__name__, s.id)
            out.append(outcome)
            if outcome.kind in ("activated", "error") or outcome.detail.startswith(
                ("shadow run started", "would start")
            ):
                busy.add(s.tool)
        return out

    async def _consider(
        self, s: Suggestion, setting: AutoSetting, is_watched: bool, act: bool
    ) -> Outcome:
        def verdict(kind: str, detail: str) -> Outcome:
            return Outcome(kind, s.tool, detail, s.id)

        try:
            limits = AutoLimits.parse(setting.limits)
        except ValueError as exc:
            return verdict("outside_limits", f"the limits for this tool are not usable: {exc}")
        active = self._runtime.engine.policy_version
        if s.base_version != active:
            return verdict("waiting", f"stale: the active version is {active} now")
        problems = scope_problems(limits, s)
        if problems:
            return verdict("outside_limits", "; ".join(problems))
        if is_watched:
            return verdict("waiting", "an earlier automatic activation is still being watched")
        row = await self._store.get_shadow_candidate()
        slot = None if row is None else row.version
        if slot != s.candidate_version:
            if slot is not None:
                return verdict("waiting", "the shadow slot is in use by another candidate")
            if not act:
                return verdict("waiting", "would start the shadow run")
            await self._runtime.set_candidate(s.candidate_version, "auto")
            return verdict("waiting", "shadow run started")
        now = self._clock()
        rep = await self._store.shadow_report(s.candidate_version, 1, expected_change(s))
        problems = evidence_problems(limits, s, rep, now)
        if problems:
            return verdict("waiting", "; ".join(problems))
        if not act:
            return verdict("waiting", "would activate")
        return await self._activate(s, limits, rep, now)

    async def _activate(
        self, s: Suggestion, limits: AutoLimits, rep: Any, now: datetime
    ) -> Outcome:
        def verdict(kind: str, detail: str) -> Outcome:
            return Outcome(kind, s.tool, detail, s.id)

        before = PolicySet(self._runtime.engine.policies, self._runtime.engine.policy_version)
        try:
            stored, _ = await self._runtime.publish(
                s.content, "auto", s.base_version, actor="learner"
            )
        except ConflictError:
            return verdict("waiting", "the rules changed first; this suggestion is stale now")
        except PublishError as exc:
            return verdict("error", str(exc))
        try:
            await self._store.decide_suggestion(
                s.id, "accepted", "auto", f"within the limits set for {s.tool}", stored.version
            )
        except ConflictError:
            return verdict("waiting", "another server handled this suggestion")
        diff = [
            {"rule_id": c.rule_id, "kind": c.kind, "fields": list(c.fields)}
            for c in diff_policies(before, parse_policies(s.content))
        ]
        evidence = {
            "feedback": len(s.feedback_ids),
            "feedback_ids": list(s.feedback_ids),
            "shadow": {
                "checks": rep.checks,
                "disagreements": rep.disagreements,
                "unexpected": rep.unexpected,
                "first_at": None if rep.first_at is None else rfc3339(rep.first_at),
                "last_at": None if rep.last_at is None else rfc3339(rep.last_at),
            },
        }
        with contextlib.suppress(ConflictError):  # the record exists already
            await self._store.add_auto_activation(
                AutoActivation(
                    id="",
                    tool=s.tool,
                    suggestion_id=s.id,
                    version=stored.version,
                    previous=s.base_version,
                    diff=diff,
                    evidence=evidence,
                    gates=s.gates,
                    authority={"kind": "auto", "limits": limits.to_json()},
                    activated_at=now,
                    watch_until=now + timedelta(minutes=limits.watch_minutes),
                    status="watching",
                )
            )
        await self._emit(
            {
                "event": "auto_activated",
                "tool": s.tool,
                "version": stored.version,
                "previous": s.base_version,
                "rule_id": s.rule_id,
                "suggestion": s.id,
            }
        )
        return verdict("activated", f"{s.rule_id} is now version {stored.version}")
