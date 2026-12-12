"""The shadow candidate is evaluated after the answer and never changes it (D-044)."""

import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from veto.api.app import create_app
from veto.engine import Engine
from veto.policy import parse_policies
from veto.state import MemoryStore

ADMIN = {"Authorization": "Bearer adm"}
BACKEND = {"X-Veto-Context-Token": "ctx"}


def _rules(limit: int) -> str:
    return f"""\
version: 1
policies:
  - id: refund-held
    description: large refunds are held
    tools: [refund]
    effect: require_approval
    violation: "call.args.amount > {limit}"
    message: held
"""


ACTIVE = _rules(100)
CANDIDATE = _rules(500)


class Rig:
    def __init__(self, api: httpx.AsyncClient, store: MemoryStore, start: str) -> None:
        self.api, self.store, self.start = api, store, start

    async def candidate(self, text: str) -> str:
        body = {"policies": text, "author": "dana", "parent": self.start}
        new = (await self.api.post("/v1/policies", headers=ADMIN, json=body)).json()["version"]
        await self.api.post(
            f"/v1/policies/{self.start}/activate", headers=ADMIN, json={"actor": "dana"}
        )
        resp = await self.api.post(
            "/v1/shadow", headers=ADMIN, json={"version": new, "actor": "dana"}
        )
        assert resp.status_code == 200
        return str(new)

    async def check(self, amount: float = 200, run: str = "r1", **extra: Any) -> dict[str, Any]:
        body = {"run_id": run, "tool": "refund", "args": {"amount": amount}, **extra}
        resp = await self.api.post("/v1/check", json=body)
        assert resp.status_code == 200
        out: dict[str, Any] = resp.json()
        return out


async def _rig(active_text: str = ACTIVE) -> tuple[Any, Rig]:
    store = MemoryStore()
    engine = Engine.from_policy_set(parse_policies(active_text, "a.yaml"))
    app = create_app(engine, store, admin_token="adm", context_token="ctx", policy_poll_seconds=0)
    return app, Rig(None, store, engine.policy_version)  # type: ignore[arg-type]


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    app, r = await _rig()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://t") as c,
    ):
        r.api = c
        yield r


async def test_the_candidate_is_evaluated_and_stored_after_the_check(rig: Rig) -> None:
    cand = await rig.candidate(CANDIDATE)
    out = await rig.check(200)
    assert out["decision"] == "require_approval"
    stored = await rig.store.get_call(out["call_id"])
    assert stored.shadow is not None
    assert (stored.shadow.version, stored.shadow.decision) == (cand, "allow")
    assert stored.shadow.violations == []


async def test_the_answer_is_identical_with_and_without_a_candidate() -> None:
    results = []
    for with_candidate in (False, True):
        app, r = await _rig()
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://t") as c,
        ):
            r.api = c
            if with_candidate:
                await r.candidate(CANDIDATE)
            out = await r.check(200)
            rec = await r.store.get_call(out["call_id"])
            out.pop("call_id")
            out.pop("latency_us")
            out["policy_version"] = rec.policy_version
            results.append((out, rec.decision, rec.violations, rec.status))
    assert results[0] == results[1]


async def test_the_candidate_sees_the_same_run_history_as_the_active_rules() -> None:
    text = """\
version: 1
policies:
  - id: needs-lookup
    description: a refund needs an earlier lookup
    tools: [refund]
    effect: block
    violation: "size(history) == 0"
    message: look it up first
"""
    app, r = await _rig(ACTIVE)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://t") as c,
    ):
        r.api = c
        await r.candidate(text)
        first = await r.check(10, run="a")
        look = await c.post("/v1/check", json={"run_id": "b", "tool": "lookup", "args": {}})
        assert look.json()["decision"] == "allow"
        second = await r.check(10, run="b")
        assert (await r.store.get_call(first["call_id"])).shadow.decision == "block"  # type: ignore[union-attr]
        assert (await r.store.get_call(second["call_id"])).shadow.decision == "allow"  # type: ignore[union-attr]


async def test_a_candidate_that_raises_does_not_change_the_answer(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    await rig.candidate(CANDIDATE)

    def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr("veto.api.app.evaluate_candidate", boom)
    caplog.set_level(logging.WARNING, logger="veto.api")
    out = await rig.check(200)
    assert out["decision"] == "require_approval"
    assert (await rig.store.get_call(out["call_id"])).shadow is None
    assert any("shadow" in r.getMessage() for r in caplog.records)


async def test_a_store_error_while_recording_is_dropped(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    await rig.candidate(CANDIDATE)

    async def broken(*_a: Any, **_k: Any) -> None:
        raise ConnectionError("db down")

    monkeypatch.setattr(rig.store, "record_shadow", broken)
    caplog.set_level(logging.WARNING, logger="veto.api")
    out = await rig.check(200)
    assert out["decision"] == "require_approval"
    assert any("shadow" in r.getMessage() for r in caplog.records)


async def test_an_idempotent_retry_is_not_shadowed_again(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await rig.candidate(CANDIDATE)
    calls: list[str] = []
    real = rig.store.record_shadow

    async def counting(call_id: str, result: Any) -> None:
        calls.append(call_id)
        await real(call_id, result)

    monkeypatch.setattr(rig.store, "record_shadow", counting)
    first = await rig.check(200, idempotency_key="k1")
    again = await rig.check(200, idempotency_key="k1")
    assert again["call_id"] == first["call_id"]
    assert calls == [first["call_id"]]


async def test_without_a_candidate_nothing_is_written(rig: Rig) -> None:
    out = await rig.check(200)
    assert (await rig.store.get_call(out["call_id"])).shadow is None


async def test_context_reaches_the_candidate(rig: Rig) -> None:
    text = """\
version: 1
policies:
  - id: needs-claim
    description: held unless the backend verified
    tools: [refund]
    effect: require_approval
    violation: "!(has(context.claim) && context.claim.verified == true)"
    message: not verified
"""
    await rig.candidate(text)
    ok = await rig.api.post(
        "/v1/check",
        json={
            "run_id": "x",
            "tool": "refund",
            "args": {"amount": 1},
            "context": {"claim": {"verified": True}},
        },
        headers=BACKEND,
    )
    no = await rig.check(1, run="y")
    assert (await rig.store.get_call(ok.json()["call_id"])).shadow.decision == "allow"  # type: ignore[union-attr]
    assert (await rig.store.get_call(no["call_id"])).shadow.decision == "require_approval"  # type: ignore[union-attr]


async def test_the_stored_latency_does_not_include_the_candidate(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from veto.shadow import evaluate_candidate as real

    def slow(*a: Any, **k: Any) -> Any:
        time.sleep(0.05)
        return real(*a, **k)

    await rig.candidate(CANDIDATE)
    monkeypatch.setattr("veto.api.app.evaluate_candidate", slow)
    out = await rig.check(200)
    assert out["latency_us"] < 40_000
    assert (await rig.store.get_call(out["call_id"])).latency_us < 40_000
    assert (await rig.store.get_call(out["call_id"])).shadow is not None
