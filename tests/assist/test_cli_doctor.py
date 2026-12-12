import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from veto.cli import main

PLANTED = "testdata/fixtures/doctor"
URL = os.environ.get("VETO_TEST_DATABASE_URL")


def test_the_planted_rules_are_found_and_the_exit_code_says_so(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = main(["rules", "doctor", "--policies", PLANTED, "--traces", "testdata/traces"])
    out = capsys.readouterr().out
    assert code == 1
    assert "[never_matched] refund-over-9000" in out
    assert "[errors] email-subject-length" in out
    assert "[overruled] refund-over-500" in out
    assert "before: size(call.args.subject) > 200" in out
    assert "after:  !has(call.args.subject) || (size(call.args.subject) > 200)" in out
    assert "gate: ok, 0 decisions change" in out
    assert "no traffic: delete-account-needs-approval" in out
    assert "None" not in out and "Traceback" not in out
    assert out.strip().splitlines()[-1].startswith("3 findings in 3 rules over 488 calls")


def test_healthy_rules_exit_zero(capsys: pytest.CaptureFixture[str]) -> None:
    """`veto rules doctor --policies policies --traces testdata/traces` on 2026-12-12."""
    code = main(["rules", "doctor", "--policies", "policies", "--traces", "testdata/traces"])
    out = capsys.readouterr().out
    assert code == 0
    assert out.strip().splitlines()[-1] == "0 findings in 0 rules over 488 calls"


def test_json_output_is_one_stable_object(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["rules", "doctor", "--policies", PLANTED, "--traces", "testdata/traces", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert code == 1
    assert data["sources"] == ["traces: testdata/traces"]
    assert data["calls"] == 488
    kinds = {(f["kind"], f["policy_id"]) for f in data["findings"]}
    assert ("errors", "email-subject-length") in kinds
    fixed = next(f for f in data["findings"] if f["kind"] == "errors")
    assert fixed["fix"]["gate_ok"] is True and fixed["fix"]["changes"] == 0
    assert data["unused_rules"] == ["delete-account-needs-approval"]


def test_a_bad_policies_directory_exits_2_with_one_line(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert main(["rules", "doctor", "--policies", str(tmp_path / "nope")]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and err[0].startswith("veto rules doctor:")


def test_missing_or_empty_traces_exit_2(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["rules", "doctor", "--policies", "policies", "--traces", str(tmp_path)]) == 2
    assert "veto rules doctor:" in capsys.readouterr().err
    empty = tmp_path / "e.jsonl"
    empty.write_text("")
    assert main(["rules", "doctor", "--policies", "policies", "--traces", str(empty)]) == 2


def test_the_default_traces_directory_is_used_when_nothing_else_is_given(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["rules", "doctor", "--policies", "policies"]) == 0
    assert "over 488 calls" in capsys.readouterr().out


def test_an_unreachable_database_exits_1_without_a_traceback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    url = "postgresql://nobody:hunter2@127.0.0.1:1/none"
    assert main(["rules", "doctor", "--policies", "policies", "--database-url", url]) == 1
    err = capsys.readouterr().err
    assert "cannot read stored calls" in err and "hunter2" not in err and "Traceback" not in err


@pytest.mark.skipif(not URL, reason="VETO_TEST_DATABASE_URL not set")
def test_stored_calls_unlock_the_approval_rate_finding(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from veto.engine import Decision, Violation
    from veto.state.base import CheckInput, Decided
    from veto.state.postgres import PostgresStore

    async def seed() -> None:
        import psycopg

        store = PostgresStore(URL or "")
        await store.open()
        async with await psycopg.AsyncConnection.connect(URL or "", autocommit=True) as conn:
            await conn.execute("TRUNCATE calls, runs")
        held = Violation("refund-large-needs-approval", "require_approval", "needs approval", False)
        for i in range(11):
            rec, _ = await store.check(
                CheckInput(
                    f"r{i}", "a", "issue_refund", {"order_id": f"A-{i}", "amount": 250.0}, None
                ),
                lambda _s: Decided(Decision("require_approval", [held], "v"), 1),
            )
            await store.decide_approval(rec.call_id, "approved", "dana", "")
        await store.close()
        assert datetime.now(UTC)

    asyncio.run(seed())
    code = main(
        [
            "rules",
            "doctor",
            "--policies",
            "policies",
            "--traces",
            "testdata/traces",
            "--database-url",
            URL or "",
        ]
    )
    out = capsys.readouterr().out
    assert code == 1
    assert "[always_approved] refund-large-needs-approval" in out
    assert "11 of 11" in out
    assert "stored calls: postgres" in out
