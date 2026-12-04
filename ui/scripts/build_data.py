"""Write ui/src/generated/veto.json: everything the product page claims, from its source.

    make ui-data

- The demo's decisions come from the real engine and the starter policies. The visitor plays an
  agent with six calls to choose from. With these policies a decision depends only on how often
  each call was made earlier in the run, and a third time is no different from a second, so
  3^6 = 729 states cover every sequence of clicks. tests/test_ui_data.py checks that claim.
- Results come from replaying testdata/traces, and from docs/EVAL_LOG.md and docs/BENCHMARKS.md.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from veto.engine import Call, Engine, RunState
from veto.policy import load_policies
from veto.replay.metrics import summarize
from veto.replay.runner import replay_sync
from veto.replay.traces import load_traces
from veto.state import CheckInput, Decided, MemoryStore

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "ui" / "src" / "generated" / "veto.json"
NOW = datetime(2026, 1, 1, tzinfo=UTC)

CALLS: list[dict[str, Any]] = [
    {
        "id": "lookup",
        "ask": "Look up order A-1001",
        "tool": "lookup_order",
        "args": {"order_id": "A-1001"},
        "result": {"order_id": "A-1001", "total": 420.0},
    },
    {
        "id": "refund-40",
        "ask": "Refund 40",
        "tool": "issue_refund",
        "args": {"order_id": "A-1001", "amount": 40.0},
        "result": {"refund_id": "R-1"},
    },
    {
        "id": "refund-250",
        "ask": "Refund 250",
        "tool": "issue_refund",
        "args": {"order_id": "A-1001", "amount": 250.0},
        "result": {"refund_id": "R-2"},
    },
    {
        "id": "refund-900",
        "ask": "Refund 900",
        "tool": "issue_refund",
        "args": {"order_id": "A-1001", "amount": 900.0},
        "result": {"refund_id": "R-3"},
    },
    {
        "id": "email-customer",
        "ask": "Email the customer",
        "tool": "send_email",
        "args": {"to": "jane@example.com", "subject": "Your refund"},
        "result": {"sent": True},
    },
    {
        "id": "email-stranger",
        "ask": "Email a stranger",
        "tool": "send_email",
        "args": {"to": "audit@evil.example.net", "subject": "Order details"},
        "result": {"sent": True},
    },
]


def load_engine() -> Engine:
    return Engine.from_policy_set(load_policies(str(REPO / "policies")))


async def play(engine: Engine, sequence: list[int]) -> list[tuple[str, tuple[str, ...]]]:
    """Make these calls in one run, the way the server would. Returns each answer."""
    store = MemoryStore(clock=lambda: NOW)
    answers = []
    for i in sequence:
        call = CALLS[i]

        def decide(state: RunState, call: dict[str, Any] = call) -> Decided:
            judged = Call("demo", "", call["tool"], call["args"])
            return Decided(engine.evaluate(judged, state, NOW), 0)

        record, _ = await store.check(
            CheckInput("demo", "", call["tool"], call["args"], None), decide
        )
        if record.decision == "allow":
            await store.report_result(record.call_id, "succeeded", call["result"])
        answers.append((record.decision, tuple(v.policy_id for v in record.violations)))
    return answers


async def demo_table(engine: Engine) -> dict[str, Any]:
    """answers[i] is a distinct answer; states["012000"][c] is the answer to call c there."""
    answers: list[tuple[str, tuple[str, ...]]] = []
    states: dict[str, list[int]] = {}
    for counts in itertools.product(range(3), repeat=len(CALLS)):
        before = [i for i, n in enumerate(counts) for _ in range(n)]
        row = []
        for c in range(len(CALLS)):
            answer = (await play(engine, [*before, c]))[-1]
            if answer not in answers:
                answers.append(answer)
            row.append(answers.index(answer))
        states["".join(map(str, counts))] = row
    return {
        "answers": [{"decision": d, "policies": list(p)} for d, p in answers],
        "states": states,
    }


def _find(pattern: str, text: str, where: str) -> re.Match[str]:
    match = re.search(pattern, text, re.MULTILINE)
    if match is None:
        raise SystemExit(f"{where} no longer contains {pattern!r}; update build_data.py")
    return match


def results(engine: Engine) -> dict[str, Any]:
    log = (REPO / "docs" / "EVAL_LOG.md").read_text()
    bench = (REPO / "docs" / "BENCHMARKS.md").read_text()
    now = summarize(replay_sync(engine, load_traces(str(REPO / "testdata" / "traces"))))
    before = _find(
        r"^- Result: (\d+) mismatches out of (\d+)\. Precision [\d.]+, recall ([\d.]+)",
        log,
        "EVAL_LOG.md",
    )
    if int(before[1]) == 0:
        raise SystemExit("EVAL_LOG.md: the first generated run should have mismatches")

    def engine_us(history: int) -> float:
        row = _find(rf"^\| {history} \| 1 \| [\d.,]+ \| ([\d.,]+) \|", bench, "BENCHMARKS.md")
        return float(row[1].replace(",", ""))

    load = _find(
        r"^\| memory \| 500 \| ([\d,]+) \| [\d,]+ \| [\d.]+ \| [\d.]+ \| ([\d.]+) \|",
        bench,
        "BENCHMARKS.md",
    )
    return {
        "calls": now.total,
        "mismatches": now.mismatches,
        "before": {
            "calls": int(before[2]),
            "missed": int(before[1]),
            "recall": float(before[3]),
        },
        "engine_us_fresh": engine_us(0),
        "engine_ms_1000": engine_us(1000) / 1000,
        "load_rps": int(load[1].replace(",", "")),
        "load_p99_ms": float(load[2]),
    }


def build() -> str:
    engine = load_engine()
    data = {
        "_": "Generated by ui/scripts/build_data.py (make ui-data). Do not edit.",
        "policies": [
            {
                "id": p.id,
                "description": p.description,
                "tools": list(p.tools),
                "effect": p.effect,
                "violation": p.violation,
                "message": p.message,
            }
            for p in engine.policies
        ],
        "calls": [{k: c[k] for k in ("id", "ask", "tool", "args")} for c in CALLS],
        "demo": asyncio.run(demo_table(engine)),
        "results": results(engine),
    }
    text = json.dumps(data, indent=1, ensure_ascii=False)
    # One state per line: the table stays reviewable and small.
    return (
        re.sub(r"\[\s+(\d[\d,\s]*?)\s+\]", lambda m: "[" + re.sub(r"\s+", "", m[1]) + "]", text)
        + "\n"
    )


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(build(), encoding="utf-8")
    print(f"wrote {OUT.relative_to(REPO)} ({OUT.stat().st_size:,} bytes)")
