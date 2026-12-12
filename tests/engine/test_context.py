from datetime import UTC, datetime
from typing import Any

from veto.engine import Call, Engine, RunState
from veto.policy import Policy, PolicySet

NOW = datetime(2026, 1, 1, tzinfo=UTC)
NEEDS_VERIFIED = "call.args.amount > 100 && !(has(context.claim) && context.claim.verified == true)"


def _engine(violation: str, on_error: Any = "violate", effect: Any = "require_approval") -> Engine:
    p = Policy("r", "", ("refund",), effect, violation, "m", on_error, "p.yaml")
    return Engine.from_policy_set(PolicySet((p,), "sha256:abc123abc123"))


def _decide(e: Engine, args: dict[str, Any], context: dict[str, Any] | None = None) -> Any:
    call = Call("r", "a", "refund", args, context or {})
    return e.evaluate(call, RunState("r", NOW, [], []), NOW)


def test_a_verified_claim_in_context_allows() -> None:
    d = _decide(_engine(NEEDS_VERIFIED), {"amount": 500}, {"claim": {"verified": True}})
    assert d.decision == "allow"


def test_the_agent_saying_verified_in_its_args_does_not_allow() -> None:
    args = {"amount": 500, "claim": {"verified": True}}
    assert _decide(_engine(NEEDS_VERIFIED), args).decision == "require_approval"


def test_no_context_holds_the_call() -> None:
    assert _decide(_engine(NEEDS_VERIFIED), {"amount": 500}).decision == "require_approval"


def test_a_rule_that_reads_a_missing_fact_follows_on_error() -> None:
    d = _decide(_engine("context.claim.verified != true"), {})
    assert d.decision == "require_approval" and d.violations[0].error is True
    assert _decide(_engine("context.claim.verified != true", "ignore"), {}).decision == "allow"


def test_context_integers_keep_their_type() -> None:
    e = _engine("context.limit != 5")
    assert _decide(e, {}, {"limit": 5}).decision == "allow"


def test_nan_in_context_fails_closed() -> None:
    d = _decide(_engine(NEEDS_VERIFIED), {"amount": 500}, {"claim": {"score": float("nan")}})
    assert d.decision == "require_approval" and d.violations[0].error is True


def test_lone_surrogate_in_context_fails_closed() -> None:
    d = _decide(_engine(NEEDS_VERIFIED), {"amount": 500}, {"claim": {"verified": "\ud800"}})
    assert d.decision == "require_approval" and d.violations[0].error is True
