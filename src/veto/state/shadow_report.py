"""The counting rules of the shadow report (D-045). Pure, shared by both stores."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from datetime import datetime

from veto.state.base import CallRecord, ShadowReport, ShadowSample

# The most disagreements a report reads. Past it the counts per rule cover the newest ones.
SCAN_CAP = 5000


def build_report(
    version: str,
    *,
    checks: int,
    disagreements: int,
    first_at: datetime | None,
    last_at: datetime | None,
    rows: Sequence[CallRecord],
    limit: int = 50,
    expected: Callable[[CallRecord], bool] | None = None,
) -> ShadowReport:
    """The counting rules of D-045. `rows` are calls the candidate disagreed on (any order).

    A row only counts if it was shadowed by `version` and its decision really differs.
    """
    real = sorted(
        (
            r
            for r in rows
            if r.shadow is not None
            and r.shadow.version == version
            and r.shadow.decision != r.decision
        ),
        key=lambda r: (r.created_at, r.call_id),
        reverse=True,
    )
    by_rule: Counter[str] = Counter()
    by_change: Counter[str] = Counter()
    samples: list[ShadowSample] = []
    for r in real:
        assert r.shadow is not None
        active = [v.policy_id for v in r.violations]
        cand = [v.policy_id for v in r.shadow.violations]
        by_rule.update(set(active) ^ set(cand))
        by_change[f"{r.decision} -> {r.shadow.decision}"] += 1
        if len(samples) < limit:
            samples.append(
                ShadowSample(
                    r.call_id,
                    r.run_id,
                    r.tool,
                    r.decision,
                    r.shadow.decision,
                    active,
                    cand,
                    r.created_at,
                )
            )
    return ShadowReport(
        version=version,
        checks=checks,
        disagreements=disagreements,
        by_rule=dict(by_rule),
        by_change=dict(by_change),
        first_at=first_at,
        last_at=last_at,
        samples=samples,
        truncated=disagreements > len(real),
        unexpected=None if expected is None else sum(1 for r in real if not expected(r)),
    )
