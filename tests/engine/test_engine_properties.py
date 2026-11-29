"""Property test: evaluate returns a Decision for any JSON-shaped input and never raises."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from veto.engine import Attempt, Call, Decision, Engine, HistoryEntry, RunState
from veto.policy import load_policies

EXTRA = """\
version: 1
policies:
  - id: nested-read
    tools: ["*"]
    effect: warn
    violation: 'call.args.x.y == 1'
    message: reads a nested key that is usually missing
"""

BASE = datetime(2026, 11, 29, tzinfo=UTC)
TOOLS = st.sampled_from(["lookup_order", "issue_refund", "send_email", "other"])

json_values = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(min_value=-(2**80), max_value=2**80)
    | st.floats(allow_nan=True, allow_infinity=True)
    | st.text(max_size=20),
    lambda children: (
        st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=8), children, max_size=4)
    ),
    max_leaves=20,
)
json_objects = st.dictionaries(
    st.sampled_from(["order_id", "amount", "to", "x", "other"]) | st.text(max_size=8),
    json_values,
    max_size=5,
)
times = st.integers(min_value=0, max_value=10**7).map(lambda s: BASE + timedelta(seconds=s))
history = st.lists(
    st.builds(
        HistoryEntry,
        call_id=st.text(max_size=5),
        tool=TOOLS,
        args=json_objects,
        status=st.sampled_from(["allowed", "succeeded", "failed"]),
        result=json_objects,
        at=times,
    ),
    max_size=20,
)
attempts = st.lists(
    st.builds(
        Attempt,
        tool=TOOLS,
        args=json_objects,
        decision=st.sampled_from(["allow", "block", "require_approval"]),
        at=times,
    ),
    max_size=20,
)


@pytest.fixture(scope="module")
def engine(tmp_path_factory: pytest.TempPathFactory) -> Engine:
    root: Path = tmp_path_factory.mktemp("policies")
    shutil.copy("policies/starter.yaml", root / "a_starter.yaml")
    (root / "b_extra.yaml").write_text(EXTRA)
    return Engine.from_policy_set(load_policies(root))


@given(tool=TOOLS, args=json_objects, hist=history, att=attempts, now=times)
def test_evaluate_never_raises(
    engine: Engine,
    tool: str,
    args: dict[str, Any],
    hist: list[HistoryEntry],
    att: list[Attempt],
    now: datetime,
) -> None:
    state = RunState(run_id="r", started_at=BASE, history=hist, attempts=att)
    decision = engine.evaluate(Call(run_id="r", agent_id="a", tool=tool, args=args), state, now)
    assert isinstance(decision, Decision)
    assert decision.decision in ("allow", "block", "require_approval")
