import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from veto.cli import main

TOKEN = "tok-123"
ROWS = {
    "feedback": [
        {
            "feedback_id": "F1",
            "call_id": "call_AAA",
            "tool": "issue_refund",
            "outcome": "approved",
            "scope": "category",
            "reviewer": "dana",
            "reason": "damaged item",
            "learnable": True,
            "created_at": "2026-12-12T10:00:00Z",
        },
        {
            "feedback_id": "F2",
            "call_id": "call_BBB",
            "tool": "send_email",
            "outcome": "denied",
            "scope": "this_call",
            "reviewer": "eli",
            "reason": "",
            "learnable": False,
            "created_at": "2026-12-12T10:05:00Z",
        },
    ]
}


@pytest.fixture(autouse=True)
def env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VETO_ADMIN_TOKEN", TOKEN)
    monkeypatch.setenv("VETO_URL", "http://veto.test")
    monkeypatch.delenv("VETO_FEEDBACK_RETENTION_DAYS", raising=False)
    monkeypatch.delenv("VETO_DATABASE_URL", raising=False)


def _serve(monkeypatch: pytest.MonkeyPatch, handler: Any) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)  # type: ignore[no-any-return]

    monkeypatch.setattr("veto.approvals_cli._transport", httpx.MockTransport(wrapped))
    return seen


def test_list_prints_one_line_per_decision(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _serve(monkeypatch, lambda r: httpx.Response(200, json=ROWS))
    assert main(["feedback", "list"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 2
    assert out[0].split()[:5] == ["F1", "approved", "category", "issue_refund", "dana"]
    assert "damaged item" in out[0] and "this_call" in out[1] and "not for learning" in out[1]
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert seen[0].url.path == "/v1/feedback"


def test_list_with_nothing_stored(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _serve(monkeypatch, lambda r: httpx.Response(200, json={"feedback": []}))
    assert main(["feedback", "list"]) == 0
    assert capsys.readouterr().out.strip() == "no feedback"


def test_filters_reach_the_query_string(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _serve(monkeypatch, lambda r: httpx.Response(200, json={"feedback": []}))
    assert (
        main(["feedback", "list", "--tool", "send_email", "--scope", "suggest", "--limit", "7"])
        == 0
    )
    assert dict(seen[0].url.params) == {"tool": "send_email", "scope": "suggest", "limit": "7"}


def test_list_without_a_token_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("VETO_ADMIN_TOKEN")
    seen = _serve(monkeypatch, lambda r: httpx.Response(200, json=ROWS))
    assert main(["feedback", "list"]) == 2
    assert seen == [] and "VETO_ADMIN_TOKEN" in capsys.readouterr().err


def test_a_server_error_is_shown_and_exits_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    err = {"error": {"code": "unauthorized", "message": "missing or wrong admin token"}}
    _serve(monkeypatch, lambda r: httpx.Response(401, json=err))
    assert main(["feedback", "list"]) == 1
    captured = capsys.readouterr()
    assert "401" in captured.err and TOKEN not in captured.out + captured.err


def test_purge_needs_a_number_of_days(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["feedback", "purge", "--database-url", "postgresql://x/y"]) == 2
    assert "--older-than-days" in capsys.readouterr().err


def test_purge_needs_a_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["feedback", "purge", "--older-than-days", "30"]) == 2
    assert "database" in capsys.readouterr().err
    monkeypatch.setenv("VETO_FEEDBACK_RETENTION_DAYS", "abc")
    assert main(["feedback", "purge", "--database-url", "postgresql://x/y"]) == 2


@pytest.mark.parametrize("days", ["0", "-1", "x"])
def test_purge_refuses_a_nonsense_number_of_days(days: str) -> None:
    with pytest.raises(SystemExit):
        main(["feedback", "purge", "--older-than-days", days, "--database-url", "postgresql://x/y"])


URL = os.environ.get("VETO_TEST_DATABASE_URL")


@pytest.mark.skipif(not URL, reason="VETO_TEST_DATABASE_URL not set")
def test_purge_deletes_old_feedback_and_keeps_new(capsys: pytest.CaptureFixture[str]) -> None:
    from veto.engine import Decision
    from veto.feedback import Conditions, FeedbackEntry
    from veto.state import CheckInput, Decided
    from veto.state.postgres import PostgresStore

    assert URL

    async def seed() -> None:
        import psycopg

        migrator = PostgresStore(URL)
        await migrator.open()  # migrates; the tables must exist before they are truncated
        await migrator.close()
        async with await psycopg.AsyncConnection.connect(URL, autocommit=True) as conn:
            await conn.execute("TRUNCATE calls, runs, feedback")
        for run, age in (("old", 40), ("new", 10)):
            when = datetime.now(UTC) - timedelta(days=age)
            store = PostgresStore(URL, clock=lambda when=when: when)  # type: ignore[misc]
            await store.open()
            held, _ = await store.check(
                CheckInput(run, "a", "t", {}, None),
                lambda _s: Decided(Decision("require_approval", [], "v"), 1),
            )
            entry = FeedbackEntry(
                held.call_id,
                run,
                "a",
                "t",
                {},
                "v",
                [],
                "approved",
                "d",
                "",
                "suggest",
                Conditions({}, {}, None),
            )
            await store.decide_approval(held.call_id, "approved", "d", "", entry)
            await store.close()

    asyncio.run(seed())
    assert main(["feedback", "purge", "--older-than-days", "30", "--database-url", URL]) == 0
    assert "purged 1 " in capsys.readouterr().out

    async def left() -> list[str]:
        store = PostgresStore(URL)
        await store.open()
        try:
            return [r.entry.run_id for r in await store.list_feedback()]
        finally:
            await store.close()

    assert asyncio.run(left()) == ["new"]
