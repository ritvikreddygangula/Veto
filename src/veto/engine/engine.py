"""Evaluates tool calls against compiled policies. No I/O beyond logging."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

from veto.engine.cel import (
    CelActivation,
    CelCompileError,
    CelEnv,
    CelEvalError,
    CompiledExpr,
    compile_bool,
    eval_bool,
    make_activation,
    new_env,
)
from veto.engine.types import Attempt, Call, Decision, HistoryEntry, RunState, Violation
from veto.policy import Policy, PolicyError, PolicySet

log = logging.getLogger("veto.engine")

WILDCARD = "*"


def _history_item(h: HistoryEntry) -> dict[str, Any]:
    return {
        "call_id": h.call_id,
        "tool": h.tool,
        "args": h.args,
        "status": h.status,
        "result": h.result,
        "at": h.at,
    }


def _attempt_item(a: Attempt) -> dict[str, Any]:
    return {"tool": a.tool, "args": a.args, "decision": a.decision, "at": a.at}


class Engine:
    def __init__(
        self,
        policy_set: PolicySet,
        compiled: tuple[CompiledExpr, ...],
        env: CelEnv,
        *,
        slow_eval_warn_ms: float = 50.0,
    ) -> None:
        self._policy_set = policy_set
        self._compiled = compiled
        self._env = env
        self._slow_eval_warn_ms = slow_eval_warn_ms

    @classmethod
    def from_policy_set(cls, ps: PolicySet, *, slow_eval_warn_ms: float = 50.0) -> Engine:
        env = new_env()
        compiled: list[CompiledExpr] = []
        for policy in ps.policies:
            try:
                compiled.append(compile_bool(env, policy.violation))
            except CelCompileError as exc:
                raise PolicyError(
                    policy.source, policy.id, f"invalid violation expression: {exc}"
                ) from exc
        return cls(ps, tuple(compiled), env, slow_eval_warn_ms=slow_eval_warn_ms)

    @property
    def slow_eval_warn_ms(self) -> float:
        return self._slow_eval_warn_ms

    @property
    def policy_version(self) -> str:
        return self._policy_set.version

    @property
    def policies(self) -> tuple[Policy, ...]:
        return self._policy_set.policies

    def evaluate(self, c: Call, st: RunState, now: datetime) -> Decision:
        """Decide a call. Never raises."""
        violations: list[Violation] = []
        try:
            violations = self._violations(c, st, now)
        except Exception:  # last resort, the contract is that evaluate never raises
            log.exception("engine failed outside policy evaluation, failing closed")
            violations = [
                Violation(p.id, p.effect, p.message, True)
                for p in self.policies
                if p.on_error == "violate" and self._applies(p, c.tool)
            ]
        return Decision(self._combine(violations), violations, self.policy_version)

    @staticmethod
    def _applies(policy: Policy, tool: str) -> bool:
        return WILDCARD in policy.tools or tool in policy.tools

    @staticmethod
    def _combine(violations: list[Violation]) -> str:
        effects = {v.effect for v in violations}
        if "block" in effects:
            return "block"
        if "require_approval" in effects:
            return "require_approval"
        return "allow"

    def _violations(self, c: Call, st: RunState, now: datetime) -> list[Violation]:
        applicable = [
            (p, expr)
            for p, expr in zip(self.policies, self._compiled, strict=True)
            if self._applies(p, c.tool)
        ]
        if not applicable:
            return []

        activation: CelActivation | None
        build_started = time.perf_counter()
        try:
            activation = make_activation(
                self._env,
                {
                    "call": {
                        "tool": c.tool,
                        "args": c.args,
                        "agent_id": c.agent_id,
                        "run_id": c.run_id,
                    },
                    "context": c.context,
                    "history": [_history_item(h) for h in st.history],
                    "attempts": [_attempt_item(a) for a in st.attempts],
                    "run": {"started_at": st.started_at, "call_count": len(st.attempts)},
                    "now": now,
                },
            )
        except CelEvalError as exc:
            log.warning("could not build activation: %s", exc)
            activation = None
        except Exception as exc:
            log.error("could not build activation: %s", exc, exc_info=True)
            activation = None
        build_ms = (time.perf_counter() - build_started) * 1000.0
        if build_ms > self._slow_eval_warn_ms:
            # Converting the run's history for CEL is per check and grows with the run, so
            # it is timed on its own: the per-policy timers below do not include it.
            log.warning(
                "building policy input slowly",
                extra={
                    "run_id": c.run_id,
                    "duration_ms": build_ms,
                    "history_len": len(st.history),
                    "attempts_len": len(st.attempts),
                },
            )

        out: list[Violation] = []
        for policy, expr in applicable:
            started = time.perf_counter()
            violated = False
            errored = False
            try:
                if activation is None:
                    errored = True
                else:
                    violated = eval_bool(expr, activation)
            except CelEvalError as exc:
                errored = True
                log.info("policy %s errored: %s", policy.id, exc, extra={"policy_id": policy.id})
            except Exception as exc:
                errored = True
                log.error(
                    "policy %s failed to evaluate: %s",
                    policy.id,
                    exc,
                    extra={"policy_id": policy.id},
                )
            duration_ms = (time.perf_counter() - started) * 1000.0
            if duration_ms > self._slow_eval_warn_ms:
                log.warning(
                    "policy %s evaluated slowly",
                    policy.id,
                    extra={"policy_id": policy.id, "duration_ms": duration_ms},
                )
            if errored:
                if policy.on_error == "violate":
                    out.append(Violation(policy.id, policy.effect, policy.message, True))
            elif violated:
                fix = policy.fix.as_dict() if policy.fix is not None else None
                out.append(Violation(policy.id, policy.effect, policy.message, False, fix))
        return out
