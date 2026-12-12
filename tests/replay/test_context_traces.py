import json
from pathlib import Path

import pytest

from veto.replay.traces import TraceError, load_traces

RULE = """\
version: 1
policies:
  - id: needs-verified
    description: held unless verified
    tools: [refund]
    effect: require_approval
    violation: "call.args.amount > 100 && !(has(context.claim) && context.claim.verified == true)"
    message: needs a verified claim
"""


def _lines(*rows: dict[str, object]) -> str:
    return "\n".join(json.dumps(r) for r in rows) + "\n"


def test_a_trace_line_carries_context(tmp_path: Path) -> None:
    f = tmp_path / "t.jsonl"
    f.write_text(
        _lines(
            {
                "run_id": "a",
                "step": 1,
                "tool": "refund",
                "args": {"amount": 500},
                "context": {"claim": {"verified": True}},
                "expect": "allow",
            },
            {
                "run_id": "b",
                "step": 1,
                "tool": "refund",
                "args": {"amount": 500},
                "expect": "require_approval",
            },
        )
    )
    lines = {t.run_id: t for t in load_traces(tmp_path)}
    assert lines["a"].context == {"claim": {"verified": True}}
    assert lines["b"].context == {}


def test_replay_applies_the_context(tmp_path: Path) -> None:
    from veto.engine import Engine
    from veto.policy import parse_policies
    from veto.replay.runner import replay_sync

    (tmp_path / "t.jsonl").write_text(
        _lines(
            {
                "run_id": "a",
                "step": 1,
                "tool": "refund",
                "args": {"amount": 500},
                "context": {"claim": {"verified": True}},
                "expect": "allow",
            },
            {
                "run_id": "b",
                "step": 1,
                "tool": "refund",
                "args": {"amount": 500},
                "expect": "require_approval",
            },
        )
    )
    engine = Engine.from_policy_set(parse_policies(RULE, "rule.yaml"))
    outcomes = replay_sync(engine, load_traces(tmp_path))
    assert [o.mismatch for o in outcomes] == [False, False]


def test_context_must_be_an_object(tmp_path: Path) -> None:
    (tmp_path / "t.jsonl").write_text(
        _lines({"run_id": "a", "step": 1, "tool": "refund", "context": [1], "expect": "allow"})
    )
    with pytest.raises(TraceError):
        load_traces(tmp_path)
