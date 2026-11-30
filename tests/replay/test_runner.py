"""Replaying traces through the real engine and memory store."""

import json
from pathlib import Path

import pytest

from veto.engine import Engine
from veto.policy import load_policies
from veto.replay.runner import StepOutcome, replay, replay_sync
from veto.replay.traces import TraceLine, load_traces


@pytest.fixture(scope="module")
def starter() -> Engine:
    return Engine.from_policy_set(load_policies("policies"))


def write(path: Path, rows: list[dict[str, object]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def step(
    run_id: str, n: int, tool: str, expect: str = "allow", **extra: object
) -> dict[str, object]:
    return {"run_id": run_id, "step": n, "tool": tool, "expect": expect, **extra}


def lookup(run_id: str, n: int, order: str = "A-1", **extra: object) -> dict[str, object]:
    return step(run_id, n, "lookup_order", args={"order_id": order}, **extra)


def refund(
    run_id: str, n: int, amount: float, expect: str = "allow", order: str = "A-1", **extra: object
) -> dict[str, object]:
    args = {"order_id": order, "amount": amount}
    return step(run_id, n, "issue_refund", expect, args=args, **extra)


def run(engine: Engine, tmp_path: Path, rows: list[dict[str, object]]) -> list[StepOutcome]:
    return replay_sync(engine, load_traces(write(tmp_path / "t.jsonl", rows)))


def time_engine(tmp_path: Path, violation: str) -> Engine:
    d = tmp_path / "pol"
    d.mkdir()
    (d / "p.yaml").write_text(
        "version: 1\npolicies:\n"
        "  - id: timed\n    description: d\n    tools: ['*']\n    effect: block\n"
        f"    violation: '{violation}'\n    message: m\n"
    )
    return Engine.from_policy_set(load_policies(d))


def test_spec_example_all_match(starter: Engine, tmp_path: Path) -> None:
    rows = [
        lookup("r1", 1, "A-1001", result={"order_id": "A-1001", "total": 42.5}),
        refund("r1", 2, 42.5, order="A-1001", result={"refund_id": "R-1"}),
        refund(
            "r2",
            1,
            20.0,
            "block",
            order="A-2002",
            expect_policies=["refund-requires-order-lookup"],
        ),
    ]
    outcomes = run(starter, tmp_path, rows)
    assert [o.decision for o in outcomes] == ["allow", "allow", "block"]
    assert not any(o.mismatch for o in outcomes)
    assert [v.policy_id for v in outcomes[2].violations] == ["refund-requires-order-lookup"]
    assert outcomes[2].missing_policies == ()


def test_steps_replay_in_order(starter: Engine, tmp_path: Path) -> None:
    # Written refund first; replay sorts by step so the lookup is seen first.
    rows = [refund("r", 2, 20.0), lookup("r", 1)]
    outcomes = run(starter, tmp_path, rows)
    assert [o.trace.step for o in outcomes] == [1, 2]
    assert [o.decision for o in outcomes] == ["allow", "allow"]


def test_outcomes_ordered_by_file_run_step(starter: Engine, tmp_path: Path) -> None:
    write(tmp_path / "b.jsonl", [lookup("a", 1)])
    write(tmp_path / "a.jsonl", [lookup("z", 1), lookup("m", 2), lookup("m", 1)])
    outcomes = replay_sync(starter, load_traces(tmp_path))
    assert [(Path(o.trace.file).name, o.trace.run_id, o.trace.step) for o in outcomes] == [
        ("a.jsonl", "m", 1),
        ("a.jsonl", "m", 2),
        ("a.jsonl", "z", 1),
        ("b.jsonl", "a", 1),
    ]


def test_same_run_id_in_two_files_is_independent(starter: Engine, tmp_path: Path) -> None:
    write(tmp_path / "a.jsonl", [lookup("r", 1)])
    write(tmp_path / "b.jsonl", [refund("r", 1, 20.0, "block")])
    outcomes = replay_sync(starter, load_traces(tmp_path))
    assert [o.decision for o in outcomes] == ["allow", "block"]
    assert [v.policy_id for v in outcomes[1].violations] == ["refund-requires-order-lookup"]
    assert not outcomes[1].mismatch


def test_result_feeds_later_policies(starter: Engine, tmp_path: Path) -> None:
    policies = tmp_path / "pol"
    policies.mkdir()
    (policies / "p.yaml").write_text(
        "version: 1\npolicies:\n"
        "  - id: refund-needs-total\n    description: d\n    tools: [issue_refund]\n"
        "    effect: block\n"
        "    violation: >-\n"
        '      !history.exists(h, h.tool == "lookup_order" && h.status == "succeeded" &&\n'
        "      has(h.result.total) && h.result.total >= call.args.amount)\n"
        "    message: m\n"
    )
    engine = Engine.from_policy_set(load_policies(policies))
    rows = [
        lookup("r", 1, result={"total": 50.0}),
        refund("r", 2, 40.0),
        lookup("q", 1),
        refund("q", 2, 40.0, "block"),
    ]
    outcomes = run(engine, tmp_path, rows)
    assert [o.decision for o in outcomes] == [
        "allow",
        "block",
        "allow",
        "allow",
    ]  # run q sorts before r
    assert not any(o.mismatch for o in outcomes)


def test_blocked_step_not_reported_but_counts_as_attempt(starter: Engine, tmp_path: Path) -> None:
    rows = [lookup("r", 1), lookup("r", 2), lookup("r", 3, expect="block")]
    outcomes = run(starter, tmp_path, rows)
    assert [o.decision for o in outcomes] == ["allow", "allow", "block"]
    assert [v.policy_id for v in outcomes[2].violations] == ["repeat-call-loop"]
    # A fourth identical call is still a loop hit: the blocked attempt counted.
    more = [*rows, lookup("r", 4, expect="block")]
    assert run(starter, tmp_path, more)[3].decision == "block"


def test_blocked_step_is_not_history(starter: Engine, tmp_path: Path) -> None:
    # The blocked lookup (loop) must not satisfy the refund's lookup requirement.
    rows = [
        lookup("r", 1, "A-9"),
        lookup("r", 2, "A-9"),
        lookup("r", 3, "A-9", expect="block"),
        refund("r", 4, 20.0, order="A-1", expect="block"),
    ]
    outcomes = run(starter, tmp_path, rows)
    assert outcomes[3].decision == "block"


def test_missing_expected_policy_is_mismatch(starter: Engine, tmp_path: Path) -> None:
    # Over the cap blocks, but not for the lookup policy listed in expect_policies...
    rows = [
        lookup("r", 1),
        refund("r", 2, 900.0, "block", expect_policies=["email-recipient-allowlist"]),
    ]
    outcomes = run(starter, tmp_path, rows)
    out = outcomes[1]
    assert out.decision == "block"
    assert out.trace.expect == "block"
    assert out.missing_policies == ("email-recipient-allowlist",)
    assert out.mismatch is True
    assert outcomes[0].mismatch is False


def test_expected_policy_present_is_not_missing(starter: Engine, tmp_path: Path) -> None:
    rows = [lookup("r", 1), refund("r", 2, 900.0, "block", expect_policies=["refund-amount-cap"])]
    assert not run(starter, tmp_path, rows)[1].mismatch


def test_decision_mismatch_flagged(starter: Engine, tmp_path: Path) -> None:
    (out,) = run(starter, tmp_path, [refund("r", 1, 20.0, "allow")])
    assert out.decision == "block" and out.mismatch


def test_default_time_is_base_plus_step(tmp_path: Path) -> None:
    engine = time_engine(tmp_path, 'now >= timestamp("2026-01-01T00:00:03Z")')
    outcomes = run(
        engine,
        tmp_path,
        [step("r", n, f"t{n}", "allow" if n < 3 else "block") for n in (1, 2, 3, 4)],
    )
    assert [o.decision for o in outcomes] == ["allow", "allow", "block", "block"]


def test_explicit_at_is_used(tmp_path: Path) -> None:
    engine = time_engine(tmp_path, 'now >= timestamp("2030-01-01T00:00:00Z")')
    rows = [
        step("r", 1, "a"),
        step("r", 2, "b", "block", at="2030-06-01T00:00:00Z"),
        step("r", 3, "c", at="2026-01-01T00:00:00+00:00"),
    ]
    assert [o.decision for o in run(engine, tmp_path, rows)] == ["allow", "block", "allow"]


def test_history_created_at_matches_step_time(tmp_path: Path) -> None:
    # The store clock returns the step time, so history entries carry it as .at.
    engine = time_engine(tmp_path, 'history.exists(h, h.at == timestamp("2026-01-01T00:00:01Z"))')
    rows = [step("r", 1, "a"), step("r", 2, "b", "block")]
    assert [o.decision for o in run(engine, tmp_path, rows)] == ["allow", "block"]


def test_run_started_at_is_first_step_time(tmp_path: Path) -> None:
    engine = time_engine(tmp_path, 'now - run.started_at >= duration("2s")')
    rows = [step("r", 5, "a"), step("r", 6, "b"), step("r", 7, "c", "block")]
    assert [o.decision for o in run(engine, tmp_path, rows)] == ["allow", "allow", "block"]


async def test_async_replay_returns_trace_lines(starter: Engine, tmp_path: Path) -> None:
    traces: list[TraceLine] = load_traces(write(tmp_path / "t.jsonl", [lookup("r", 1)]))
    outcomes = await replay(starter, traces)
    assert outcomes[0].trace is traces[0]
