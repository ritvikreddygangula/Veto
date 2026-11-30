"""Engine evaluate benchmarks (spec section 18). Skipped in `make test`; run with `make bench`.

The matrix: run history of 0, 10, 100 and 1000 entries, crossed with 1, 5 and 20 policies
that all apply to the call. The policies cycle through the shapes real policies take: a
history scan, an attempts scan, and plain checks on the call. Numbers reach the docs only
through docs/BENCHMARKS.md, with the command, hardware and date next to them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

from veto.engine import Attempt, Call, Engine, HistoryEntry, RunState
from veto.policy import load_policies

BASE = datetime(2026, 11, 29, tzinfo=UTC)
HISTORY_SIZES = (0, 10, 100, 1000)
POLICY_COUNTS = (1, 5, 20)

# Each shape is (violation, tools). Every one applies to issue_refund, and none fires on the
# benchmark call, so all of them are evaluated to the end and the decision is allow.
SHAPES = (
    (
        '!history.exists(h, h.tool == "lookup_order" && h.status == "succeeded"'
        " && h.args.order_id == call.args.order_id)",
        "[issue_refund]",
    ),
    ("attempts.filter(a, a.tool == call.tool && a.args == call.args).size() >= {n}", '["*"]'),
    ("has(call.args.amount) && call.args.amount > {cap}.0", "[issue_refund]"),
    ('has(call.args.order_id) && call.args.order_id.startsWith("Z-{n}")', "[issue_refund]"),
)


def _policy_file(directory: Path, count: int) -> Path:
    lines = ["version: 1", "policies:"]
    for i in range(count):
        violation, tools = SHAPES[i % len(SHAPES)]
        expr = violation.format(n=i + 2, cap=1000 + i)
        lines += [
            f"  - id: bench-{i}",
            f"    tools: {tools}",
            "    effect: block",
            f"    violation: '{expr}'",
            f"    message: bench policy {i}",
        ]
    path = directory / f"policies_{count}.yaml"
    path.write_text("\n".join(lines) + "\n")
    return path


@pytest.fixture(scope="module")
def engines(tmp_path_factory: pytest.TempPathFactory) -> dict[int, Engine]:
    directory = tmp_path_factory.mktemp("bench-policies")
    return {
        n: Engine.from_policy_set(load_policies(str(_policy_file(directory, n))))
        for n in POLICY_COUNTS
    }


def _state(size: int) -> RunState:
    # The looked-up order is the last one, so the history scan walks the whole run.
    history = [
        HistoryEntry(
            call_id=f"c{i}",
            tool="lookup_order",
            args={"order_id": f"A-{i}"},
            status="succeeded",
            result={"order_id": f"A-{i}", "total": 42.5, "items": [{"sku": f"S-{i}", "qty": 1}]},
            at=BASE + timedelta(seconds=i),
        )
        for i in range(size)
    ]
    attempts = [Attempt(h.tool, h.args, "allow", h.at) for h in history]
    return RunState(run_id="bench", started_at=BASE, history=history, attempts=attempts)


def _call(size: int) -> Call:
    order = f"A-{size - 1}" if size else "A-0"
    return Call("bench", "agent", "issue_refund", {"order_id": order, "amount": 42.5})


@pytest.mark.parametrize("policies", POLICY_COUNTS)
@pytest.mark.parametrize("history", HISTORY_SIZES)
def test_bench_evaluate(
    benchmark: BenchmarkFixture, engines: dict[int, Engine], history: int, policies: int
) -> None:
    engine = engines[policies]
    assert (
        sum(1 for p in engine.policies if "issue_refund" in p.tools or "*" in p.tools) == policies
    )
    state = _state(history)
    call = _call(history)
    benchmark.extra_info.update({"history": history, "policies": policies})
    decision = benchmark(engine.evaluate, call, state, BASE + timedelta(hours=1))
    # With no history the lookup policy fires; everywhere else nothing does.
    expected = "block" if history == 0 else "allow"
    assert decision.decision == expected
    assert not any(v.error for v in decision.violations)
