"""Trusted context over HTTP: accepted only with the context token (D-041, D-042)."""

import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import Policy, PolicySet
from veto.state.memory import MemoryStore

CTX_TOKEN = "ctx-token-123"
ADMIN = "admin-token"
HDR = {"X-Veto-Context-Token": CTX_TOKEN}
AUTH = {"Authorization": f"Bearer {ADMIN}"}
RULE = Policy(
    "needs-verified",
    "",
    ("refund",),
    "require_approval",
    "call.args.amount > 100 && !(has(context.claim) && context.claim.verified == true)",
    "needs a verified claim",
    "violate",
    "p.yaml",
)
CLAIM = {"claim": {"verified": True, "ssn": "123-45-6789"}}


def _app(context_token: str | None = CTX_TOKEN, **kw: Any) -> Any:
    engine = Engine.from_policy_set(PolicySet((RULE,), "sha256:abc123abc123"))
    return create_app(
        engine,
        MemoryStore(),
        admin_token=ADMIN,
        context_token=context_token,
        policy_poll_seconds=0,
        **kw,
    )


async def _client(app: Any) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://t")


@pytest.fixture
async def api() -> AsyncIterator[httpx.AsyncClient]:
    app = _app()
    async with app.router.lifespan_context(app), await _client(app) as c:
        yield c


def _body(run: str = "r1", args: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    return {
        "run_id": run,
        "agent_id": "bot",
        "tool": "refund",
        "args": args if args is not None else {"amount": 500},
        **extra,
    }


async def _no_run(api: httpx.AsyncClient, run: str = "r1") -> None:
    assert (await api.get(f"/v1/runs/{run}")).status_code == 404


async def test_context_without_the_token_is_400_and_stores_nothing(
    api: httpx.AsyncClient,
) -> None:
    resp = await api.post("/v1/check", json=_body(context=CLAIM))
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "untrusted_context"
    await _no_run(api)


async def test_context_with_a_wrong_token_is_400_and_stores_nothing(
    api: httpx.AsyncClient,
) -> None:
    resp = await api.post(
        "/v1/check", json=_body(context=CLAIM), headers={"X-Veto-Context-Token": "nope"}
    )
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "untrusted_context"
    await _no_run(api)


async def test_a_missing_and_a_wrong_token_get_the_same_message(api: httpx.AsyncClient) -> None:
    missing = await api.post("/v1/check", json=_body(context=CLAIM))
    wrong = await api.post(
        "/v1/check", json=_body(context=CLAIM), headers={"X-Veto-Context-Token": "nope"}
    )
    assert missing.json() == wrong.json()


async def test_context_when_the_server_has_no_token_is_400() -> None:
    app = _app(context_token=None)
    async with app.router.lifespan_context(app), await _client(app) as api:
        resp = await api.post("/v1/check", json=_body(context=CLAIM), headers=HDR)
        assert resp.status_code == 400
        assert "VETO_CONTEXT_TOKEN" in resp.json()["error"]["message"]
        await _no_run(api)


async def test_an_empty_context_object_still_needs_the_token(api: httpx.AsyncClient) -> None:
    resp = await api.post("/v1/check", json=_body(context={}))
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "untrusted_context"


@pytest.mark.parametrize("bad", [[1], "text", None, 5])
async def test_context_must_be_an_object(api: httpx.AsyncClient, bad: Any) -> None:
    resp = await api.post("/v1/check", json=_body(context=bad), headers=HDR)
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "invalid_request"
    await _no_run(api)


async def test_the_token_header_without_context_holds_the_call(api: httpx.AsyncClient) -> None:
    resp = await api.post("/v1/check", json=_body(), headers=HDR)
    assert resp.status_code == 200 and resp.json()["decision"] == "require_approval"


async def test_a_verified_claim_from_the_backend_allows(api: httpx.AsyncClient) -> None:
    resp = await api.post("/v1/check", json=_body(context=CLAIM), headers=HDR)
    assert resp.status_code == 200 and resp.json()["decision"] == "allow"


async def test_the_backend_saying_not_verified_holds(api: httpx.AsyncClient) -> None:
    resp = await api.post(
        "/v1/check", json=_body(context={"claim": {"verified": False}}), headers=HDR
    )
    assert resp.json()["decision"] == "require_approval"


async def test_the_agent_claiming_verified_in_args_is_held(api: httpx.AsyncClient) -> None:
    args = {"amount": 500, "claim": {"verified": True}}
    resp = await api.post("/v1/check", json=_body(args=args))
    assert resp.json()["decision"] == "require_approval"


async def test_context_is_not_on_the_agent_endpoints(api: httpx.AsyncClient) -> None:
    resp = await api.post("/v1/check", json=_body(context=CLAIM), headers=HDR)
    call_id = resp.json()["call_id"]
    assert "123-45-6789" not in (await api.get("/v1/runs/r1")).text
    assert "claim" not in (await api.get(f"/v1/calls/{call_id}")).text
    assert "claim" not in resp.text


async def test_admins_see_the_context_on_approvals(api: httpx.AsyncClient) -> None:
    ctx = {"claim": {"verified": False}}
    await api.post("/v1/check", json=_body(context=ctx), headers=HDR)
    (held,) = (await api.get("/v1/approvals", headers=AUTH)).json()["approvals"]
    assert held["context"] == ctx


async def test_the_token_is_not_in_the_access_log_or_errors(
    api: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    wrong = await api.post(
        "/v1/check", json=_body(context=CLAIM), headers={"X-Veto-Context-Token": "wrong-secret"}
    )
    ok = await api.post("/v1/check", json=_body(run="r2", context=CLAIM), headers=HDR)
    logged = " ".join(r.getMessage() + str(r.__dict__) for r in caplog.records)
    for secret in (CTX_TOKEN, "wrong-secret", "123-45-6789"):
        assert secret not in logged
        assert secret not in wrong.text and secret not in ok.text.replace("123-45-6789", "")


async def test_an_idempotent_retry_ignores_new_context(api: httpx.AsyncClient) -> None:
    first = await api.post(
        "/v1/check", json=_body(idempotency_key="k1", context=CLAIM), headers=HDR
    )
    again = await api.post(
        "/v1/check",
        json=_body(idempotency_key="k1", context={"claim": {"verified": False}}),
        headers=HDR,
    )
    assert again.json()["call_id"] == first.json()["call_id"]
    assert again.json()["decision"] == "allow"


async def test_approving_copies_context_into_feedback_and_redacts_context_paths() -> None:
    app = _app(feedback_redact=("context.claim.ssn",))
    async with app.router.lifespan_context(app), await _client(app) as api:
        ctx = {"claim": {"verified": False, "ssn": "123-45-6789"}}
        held = await api.post("/v1/check", json=_body(context=ctx), headers=HDR)
        call_id = held.json()["call_id"]
        done = await api.post(
            f"/v1/calls/{call_id}/approve",
            headers=AUTH,
            json={"reviewer": "dana", "reason": "ok", "scope": "this_call"},
        )
        assert done.status_code == 200
        (row,) = (await api.get("/v1/feedback", headers=AUTH)).json()["feedback"]
        assert row["context"] == {"claim": {"verified": False}}


async def test_nan_in_context_fails_closed(api: httpx.AsyncClient) -> None:
    body = '{"run_id":"r9","tool":"refund","args":{"amount":500},"context":{"claim":{"x":NaN}}}'
    resp = await api.post(
        "/v1/check", content=body, headers={**HDR, "content-type": "application/json"}
    )
    assert resp.status_code == 400  # the body parser refuses NaN before any rule sees it
