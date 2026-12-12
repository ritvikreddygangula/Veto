"""Where the calls a check looks at come from."""

from __future__ import annotations

from pathlib import Path

from veto.replay.traces import TraceLine, load_traces
from veto.state.base import CallRecord


def traces_sample(path: str | Path) -> list[TraceLine]:
    """Trace files, labeled or not: a file or a directory of .jsonl."""
    return load_traces(path)


def stored_sample(calls: list[CallRecord]) -> list[TraceLine]:
    """Stored calls as trace lines. `expect` is what Veto decided then, not a label.

    Replaying them treats every allowed call as succeeded, so a failed lookup is not
    reproduced (the trace format's known limit).
    """
    return [
        TraceLine(
            file="store",
            line=i,
            run_id=c.run_id,
            step=c.seq,
            tool=c.tool,
            args=c.args,
            expect=c.decision,
            expect_policies=None,
            result=c.result,
            at=c.created_at,
            note="",
        )
        for i, c in enumerate(calls, start=1)
    ]
