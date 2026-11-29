"""cel-expr-python 0.1.4 segfaults when map equality meets a lone UTF-16 surrogate.

Each probe runs in a subprocess so a regression fails this test instead of killing
the test run. The adapter must refuse such strings in the call being checked and
escape them in earlier calls (D-016).
"""

from __future__ import annotations

import subprocess
import sys
import textwrap

PROBE = textwrap.dedent(
    """
    import sys
    from datetime import UTC, datetime
    from veto.engine.cel import CelEvalError, compile_bool, eval_bool, make_activation, new_env

    bad = {"x": "\\ud800"} if sys.argv[1] == "value" else {"\\udfff": 1}
    where = sys.argv[2]
    env = new_env()
    src = "attempts.filter(a, a.tool == call.tool && a.args == call.args).size() >= 0"
    now = datetime.now(UTC)
    call_args = bad if where == "call" else {"x": "ok"}
    attempt_args = bad if where == "attempts" else {"x": "ok"}
    data = {
        "call": {"tool": "t", "args": call_args}, "run": {}, "history": [],
        "attempts": [{"tool": "t", "args": attempt_args, "decision": "allow", "at": now}],
        "now": now,
    }
    try:
        print("result", eval_bool(compile_bool(env, src), make_activation(env, data)))
    except CelEvalError as exc:
        print("error", exc)
    """
)


def _probe(kind: str, where: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", PROBE, kind, where], capture_output=True, text=True, timeout=30
    )


def test_lone_surrogate_in_call_is_refused_without_crashing() -> None:
    for kind in ("value", "key"):
        proc = _probe(kind, "call")
        assert proc.returncode == 0, f"crashed: {proc.returncode} {proc.stderr[-300:]}"
        assert proc.stdout.startswith("error"), proc.stdout
        assert "surrogate" in proc.stdout


def test_lone_surrogate_in_earlier_attempt_is_escaped_without_crashing() -> None:
    for kind in ("value", "key"):
        proc = _probe(kind, "attempts")
        assert proc.returncode == 0, f"crashed: {proc.returncode} {proc.stderr[-300:]}"
        assert proc.stdout.strip() == "result True", proc.stdout
