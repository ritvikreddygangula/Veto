"""GET /v1/shadow carries the report (D-045)."""

import httpx
import pytest
from test_shadow_eval import ACTIVE, CANDIDATE, Rig, _rig  # type: ignore[import-not-found]

ADMIN = {"Authorization": "Bearer adm"}


@pytest.fixture
async def rig():  # type: ignore[no-untyped-def]
    app, r = await _rig(ACTIVE)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://t") as c,
    ):
        r.api = c
        yield r


async def test_the_report_for_the_candidate(rig: Rig) -> None:
    cand = await rig.candidate(CANDIDATE)
    for run, amount in (("a", 50), ("b", 200), ("c", 600)):
        await rig.check(amount, run=run)
    body = (await rig.api.get("/v1/shadow", headers=ADMIN)).json()
    rep = body["report"]
    assert body["candidate"] == cand and rep["version"] == cand
    assert (rep["checks"], rep["disagreements"]) == (3, 1)
    assert rep["by_rule"] == {"refund-held": 1}
    assert rep["by_change"] == {"require_approval -> allow": 1}
    (sample,) = rep["samples"]
    assert (sample["run_id"], sample["tool"]) == ("b", "refund")
    assert sample["active_decision"] == "require_approval"
    assert sample["candidate_decision"] == "allow"
    assert sample["active_rules"] == ["refund-held"] and sample["candidate_rules"] == []
    assert rep["first_at"].endswith("Z") and rep["last_at"].endswith("Z")


async def test_no_candidate_means_no_report(rig: Rig) -> None:
    body = (await rig.api.get("/v1/shadow", headers=ADMIN)).json()
    assert body["candidate"] is None and body["report"] is None


async def test_a_report_for_a_version_that_was_never_a_candidate_is_zeros(rig: Rig) -> None:
    resp = await rig.api.get("/v1/shadow?version=sha256:000000000000", headers=ADMIN)
    assert resp.json()["report"]["checks"] == 0


async def test_the_report_survives_clearing_the_candidate(rig: Rig) -> None:
    cand = await rig.candidate(CANDIDATE)
    await rig.check(200)
    await rig.api.post("/v1/shadow", headers=ADMIN, json={"version": None, "actor": "dana"})
    assert (await rig.api.get("/v1/shadow", headers=ADMIN)).json()["report"] is None
    rep = (await rig.api.get(f"/v1/shadow?version={cand}", headers=ADMIN)).json()["report"]
    assert (rep["checks"], rep["disagreements"]) == (1, 1)


async def test_the_report_needs_the_admin_token(rig: Rig) -> None:
    assert (await rig.api.get("/v1/shadow?version=x")).status_code == 401
