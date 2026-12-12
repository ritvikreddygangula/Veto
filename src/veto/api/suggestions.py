"""Routes for suggested rule changes (D-047 to D-050). All admin only.

The CLI checks a suggestion before it sends it, but the server does not trust that: it compiles
the rule set again, wants exactly one rule changed, no locked rule touched, and the base to be
the rule set that is live now.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse

from veto.api.body import parse_body
from veto.api.errors import ApiError, store_errors
from veto.api.models import (
    SuggestionActorRequest,
    SuggestionDecisionRequest,
    SuggestionRequest,
    suggestion_json,
)
from veto.api.runtime import PolicyRuntime, PublishError
from veto.engine import Engine
from veto.learn.scope import Scope, scope_clause, scope_matches
from veto.policy import PolicyError, PolicySet, dump_policies, parse_policies
from veto.policy.diff import diff_policies, locked_changes
from veto.state.base import (
    CallRecord,
    ConflictError,
    PolicyVersion,
    ShadowReport,
    Store,
    Suggestion,
    utc_now,
)


def _invalid(message: str) -> ApiError:
    return ApiError(400, "invalid_request", message)


def check_scope(raw: dict[str, Any]) -> None:
    """Refuse a scope that could not be turned into a rule clause."""
    try:
        scope_clause(Scope.from_json(raw), include_tool=False)
    except (ValueError, TypeError, KeyError, AttributeError):
        raise _invalid("scope: not a usable scope") from None


def check_change(body: SuggestionRequest, active: PolicySet) -> PolicySet:
    """Compile the suggested rule set and check it changes exactly one unlocked rule."""
    if body.gates.get("passed") is not True:
        raise _invalid("gates: the suggestion did not pass its checks")
    check_scope(body.scope)
    try:
        parsed = parse_policies(body.content)
        Engine.from_policy_set(parsed)
    except PolicyError as exc:
        why = exc.reason + (f" (rule {exc.policy_id})" if exc.policy_id else "")
        raise ApiError(400, "invalid_policies", why) from None
    changes = diff_policies(active, parsed)
    if len(changes) != 1 or changes[0].kind == "removed":
        raise _invalid("a suggestion must change or add exactly one rule")
    locked = locked_changes(active, parsed)
    if locked:
        raise ApiError(400, "invalid_policies", f"locked rules cannot be changed: {locked[0]}")
    if changes[0].rule_id != body.rule_id:
        raise _invalid(f"the changed rule is {changes[0].rule_id}, not {body.rule_id}")
    return parsed


INTENDED = {"narrow": "allow", "hold": "require_approval"}


def expected_change(s: Suggestion) -> Callable[[CallRecord], bool]:
    """A disagreement is expected when the call is in the suggestion's scope and the candidate
    decided what the template is for (D-050). Anything else is a surprise."""
    scope = Scope.from_json(s.scope)
    want = INTENDED[s.template]

    def expected(rec: CallRecord) -> bool:
        return (
            rec.shadow is not None
            and rec.shadow.decision == want
            and scope_matches(scope, rec.tool, rec.args, rec.context)
        )

    return expected


def is_stale(s: Suggestion, active: str) -> bool:
    """A proposal whose base is no longer live. A decided one is history, not stale."""
    return s.status == "proposed" and s.base_version != active


def shadow_problems(rep: ShadowReport, minimum: int) -> list[str]:
    """Why a shadow run is not clean enough to accept (empty when it is)."""
    problems = []
    if rep.checks < minimum:
        problems.append(f"{rep.checks} checks, at least {minimum} needed")
    if rep.unexpected:
        problems.append(f"{rep.unexpected} unexpected disagreements")
    if rep.truncated:
        problems.append("too many disagreements to read them all")
    return problems


def install_suggestion_routes(
    app: FastAPI,
    runtime: PolicyRuntime,
    store: Store,
    admin: Sequence[Any],
    clock: Callable[..., Any] = utc_now,
    min_shadow: int = 20,
) -> None:
    async def live_version() -> str:
        await runtime.sync()
        return runtime.engine.policy_version

    @app.post("/v1/suggestions", status_code=201, dependencies=admin)
    async def create(request: Request) -> JSONResponse:
        body = await parse_body(request, SuggestionRequest)
        with store_errors():
            setting = await store.get_auto_setting(body.tool)
        if setting is None or setting.mode == "manual":
            raise ApiError(
                409,
                "mode_manual",
                f"{body.tool} is in manual mode: run `veto auto set {body.tool} --mode suggest`",
            )
        active = await live_version()
        if body.base_version != active:
            raise ApiError(409, "stale_suggestion", f"the active version is {active} now")
        parsed = check_change(body, PolicySet(runtime.engine.policies, active))
        pv = PolicyVersion(
            parsed.version, dump_policies(parsed.policies), body.author, active, clock()
        )
        try:
            with store_errors():
                await store.put_policy_version(pv)
                made = await store.add_suggestion(
                    Suggestion(
                        id="",
                        status="proposed",
                        template=body.template,
                        tool=body.tool,
                        rule_id=body.rule_id,
                        base_version=body.base_version,
                        candidate_version=parsed.version,
                        content=body.content,
                        scope=body.scope,
                        reason=body.reason,
                        feedback_ids=body.feedback_ids,
                        gates=body.gates,
                        author=body.author,
                        created_at=clock(),
                    )
                )
        except ApiError as exc:
            if isinstance(exc.__cause__, ConflictError):
                raise ApiError(409, "already_suggested", exc.message) from None
            raise
        request.state.log_fields = {"suggestion": made.id, "author": body.author}
        return JSONResponse(suggestion_json(made, stale=False), status_code=201)

    @app.get("/v1/suggestions", dependencies=admin)
    async def list_all(
        status: str | None = Query(None, pattern="^(proposed|accepted|rejected)$"),
        limit: int = Query(100, ge=1, le=500),
    ) -> JSONResponse:
        with store_errors():
            active = await live_version()
            rows = await store.list_suggestions(status, limit)
        return JSONResponse(
            {
                "active": active,
                "suggestions": [
                    suggestion_json(s, stale=is_stale(s, active), content=False) for s in rows
                ],
            }
        )

    @app.get("/v1/suggestions/{suggestion_id}", dependencies=admin)
    async def show(suggestion_id: str) -> JSONResponse:
        with store_errors():
            active = await live_version()
            s = await store.get_suggestion(suggestion_id)
            rep = await store.shadow_report(s.candidate_version, 1, expected_change(s))
        out = suggestion_json(s, stale=is_stale(s, active))
        out["shadow"] = {
            "checks": rep.checks,
            "disagreements": rep.disagreements,
            "unexpected": rep.unexpected,
            "truncated": rep.truncated,
            "minimum": min_shadow,
            "clean": not shadow_problems(rep, min_shadow),
        }
        return JSONResponse(out)

    @app.post("/v1/suggestions/{suggestion_id}/reject", dependencies=admin)
    async def reject(suggestion_id: str, request: Request) -> JSONResponse:
        body = await parse_body(request, SuggestionDecisionRequest)
        with store_errors():
            done = await store.decide_suggestion(
                suggestion_id, "rejected", body.reviewer, body.reason
            )
            active = await live_version()
        request.state.log_fields = {"suggestion": done.id, "author": body.reviewer}
        return JSONResponse(suggestion_json(done, stale=is_stale(done, active)))

    async def open_suggestion(suggestion_id: str) -> Suggestion:
        """The suggestion, if it can still be acted on: proposed and built on the live rules."""
        s = await store.get_suggestion(suggestion_id)
        if s.status != "proposed":
            raise ApiError(409, "conflict", f"suggestion is already {s.status}")
        active = await live_version()
        if s.base_version != active:
            raise ApiError(409, "stale_suggestion", f"the active version is {active} now")
        return s

    @app.post("/v1/suggestions/{suggestion_id}/shadow", dependencies=admin)
    async def shadow(suggestion_id: str, request: Request) -> JSONResponse:
        body = await parse_body(request, SuggestionActorRequest)
        try:
            with store_errors():
                s = await open_suggestion(suggestion_id)
                content = (await store.get_policy_version(s.candidate_version)).content
                await store.put_policy_version(
                    PolicyVersion(
                        s.candidate_version, content, "suggestion", s.base_version, clock()
                    )
                )
                row = await runtime.set_candidate(s.candidate_version, body.actor)
        except PublishError as exc:
            raise ApiError(400, "invalid_policies", str(exc)) from None
        request.state.log_fields = {"suggestion": s.id, "candidate": row.version}
        return JSONResponse({"candidate": row.version})

    @app.post("/v1/suggestions/{suggestion_id}/accept", dependencies=admin)
    async def accept(suggestion_id: str, request: Request) -> JSONResponse:
        body = await parse_body(request, SuggestionDecisionRequest)
        try:
            with store_errors():
                s = await open_suggestion(suggestion_id)
                rep = await store.shadow_report(s.candidate_version, 1, expected_change(s))
                problems = shadow_problems(rep, min_shadow)
                if problems:
                    raise ApiError(
                        409,
                        "shadow_not_clean",
                        "the shadow run is not clean: " + ", ".join(problems),
                    )
                stored, _ = await runtime.publish(
                    s.content, body.reviewer, s.base_version, actor="learner"
                )
                done = await store.decide_suggestion(
                    s.id, "accepted", body.reviewer, body.reason, stored.version
                )
        except PublishError as exc:
            raise ApiError(400, "invalid_policies", str(exc)) from None
        request.state.log_fields = {"suggestion": done.id, "author": body.reviewer}
        return JSONResponse(suggestion_json(done, stale=False))
