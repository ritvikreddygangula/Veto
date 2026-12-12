"""The live rules: which engine decides now, and how it changes (D-037 to D-040).

Publishing compiles first, writes to the store, then swaps one reference. Every check reads
`runtime.engine` once, so it sees the old rules or the new ones, never a mix.
"""

from __future__ import annotations

import contextlib
import dataclasses
import logging
from typing import Literal

from veto.engine import Engine
from veto.policy import PolicyError, PolicySet, dump_policies, parse_policies
from veto.policy.diff import locked_changes
from veto.state.base import ConflictError, PolicyVersion, ShadowCandidate, Store, utc_now

log = logging.getLogger("veto.api")


class PublishError(Exception):
    """The rule set cannot be used. The message says why; nothing was stored."""


def engine_from_version(pv: PolicyVersion, *, slow_eval_warn_ms: float = 50.0) -> Engine:
    """Compile a stored version. The set's version is the stored id, not a recomputed hash."""
    parsed = parse_policies(pv.content, f"version {pv.version}")
    return Engine.from_policy_set(
        dataclasses.replace(parsed, version=pv.version), slow_eval_warn_ms=slow_eval_warn_ms
    )


class PolicyRuntime:
    def __init__(self, engine: Engine, store: Store) -> None:
        self.engine = engine
        self.candidate: Engine | None = None  # the shadow candidate, if one is loaded (D-043)
        self._store = store
        self._slow_ms = engine.slow_eval_warn_ms
        self._started = False
        self._failed: str | None = None  # the last stored version that would not compile
        self._candidate_failed: str | None = None

    def _current_set(self) -> PolicySet:
        return PolicySet(self.engine.policies, self.engine.policy_version)

    async def sync(self) -> None:
        """Seed an empty store with the starting rules, or follow the store (D-038)."""
        active = await self._store.get_active_policy()
        if active is None:
            seed = PolicyVersion(
                self.engine.policy_version,
                dump_policies(self.engine.policies),
                "seed",
                None,
                utc_now(),
            )
            with contextlib.suppress(ConflictError):  # another server seeded first: follow it
                await self._store.publish_policy(seed, None)
            active = await self._store.get_active_policy()
        first = not self._started
        self._started = True
        differs = active is not None and active.version != self.engine.policy_version
        if differs and await self.refresh() and first and active is not None:
            log.warning(
                "the rules on disk differ from the active stored version %s, which is "
                "served; publish to change rules",
                active.version,
            )

    async def refresh(self) -> bool:
        """One poll step: follow the store's active version and its shadow candidate."""
        changed = await self._refresh_active()
        await self._refresh_candidate()
        return changed

    async def _refresh_candidate(self) -> None:
        row = await self._store.get_shadow_candidate()
        want = None if row is None else row.version
        if want is not None and want == self.engine.policy_version:
            # Comparing a version with itself says nothing: it became active, so clear the
            # slot for good, or rolling back later would bring the old candidate back.
            await self._store.set_shadow_candidate(None, "system")
            want = None
        if want is None:
            self.candidate = None
            return
        if self.candidate is not None and self.candidate.policy_version == want:
            return
        if want == self._candidate_failed:
            return
        try:
            stored = await self._store.get_policy_version(want)
            self.candidate = engine_from_version(stored, slow_eval_warn_ms=self._slow_ms)
            self._candidate_failed = None
        except Exception as exc:  # a bad candidate must never affect a check
            self._candidate_failed = want
            self.candidate = None
            log.error("shadow candidate %s cannot be loaded (%s)", want, type(exc).__name__)

    async def set_candidate(self, version: str | None, actor: str) -> ShadowCandidate:
        """Load a stored version as the shadow candidate, or clear the slot with None."""
        await self.sync()
        if version is None:
            row = await self._store.set_shadow_candidate(None, actor)
            self.candidate = None
            return row
        if version == self.engine.policy_version:
            raise PublishError("that version is the active one: nothing to compare it with")
        stored = await self._store.get_policy_version(version)
        try:
            engine = engine_from_version(stored, slow_eval_warn_ms=self._slow_ms)
        except PolicyError as exc:
            raise PublishError(f"that version cannot be loaded: {exc.reason}") from None
        row = await self._store.set_shadow_candidate(version, actor)
        self.candidate = engine
        self._candidate_failed = None
        return row

    async def _candidate_became_active(self, actor: str) -> None:
        if (
            self.candidate is not None
            and self.candidate.policy_version == self.engine.policy_version
        ):
            self.candidate = None
            await self._store.set_shadow_candidate(None, actor)

    async def _refresh_active(self) -> bool:
        active = await self._store.get_active_policy()
        if (
            active is None
            or active.version == self.engine.policy_version
            or active.version == self._failed
        ):
            return False
        try:
            engine = engine_from_version(active, slow_eval_warn_ms=self._slow_ms)
        except Exception as exc:  # a bad row must never take the server down or half-apply
            self._failed = active.version
            log.error(
                "active rule set %s cannot be loaded (%s); still serving %s",
                active.version,
                type(exc).__name__,
                self.engine.policy_version,
            )
            return False
        self._failed = None
        self.engine = engine
        log.info("now serving rule set %s", active.version)
        return True

    async def publish(
        self,
        text: str,
        author: str,
        parent: str,
        *,
        actor: Literal["human", "learner"] = "human",
    ) -> tuple[PolicyVersion, list[str]]:
        """Compile, store and switch to a new rule set. Returns it and the locked rules changed.

        Raises PublishError (nothing stored) or ConflictError (stale parent).
        """
        await self.sync()
        try:
            parsed = parse_policies(text)
            engine = Engine.from_policy_set(parsed, slow_eval_warn_ms=self._slow_ms)
        except PolicyError as exc:
            raise PublishError(
                f"{exc.reason}" + (f" (rule {exc.policy_id})" if exc.policy_id else "")
            ) from None
        if not parsed.policies:
            raise PublishError("a rule set needs at least one rule: an empty one allows every call")
        locked = locked_changes(self._current_set(), parsed)
        if locked and actor == "learner":
            raise PublishError(f"locked rules cannot be changed by a learner: {', '.join(locked)}")
        pv = PolicyVersion(
            parsed.version, dump_policies(parsed.policies), author, parent, utc_now()
        )
        stored = await self._store.publish_policy(pv, parent)
        self.engine = engine
        self._failed = None
        await self._candidate_became_active(author)
        return stored, locked

    async def activate(
        self, version: str, expected_active: str | None, actor: str
    ) -> PolicyVersion:
        """Make a stored version live. It is compiled before anything is written."""
        await self.sync()
        stored = await self._store.get_policy_version(version)
        try:
            engine = engine_from_version(stored, slow_eval_warn_ms=self._slow_ms)
        except PolicyError as exc:
            raise PublishError(f"that version cannot be loaded: {exc.reason}") from None
        result = await self._store.activate_policy(version, expected_active, actor)
        self.engine = engine
        self._failed = None
        await self._candidate_became_active(actor)
        return result
