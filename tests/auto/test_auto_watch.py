"""The judgment of an automatic activation from call statistics (D-054)."""

from veto.auto.limits import AutoLimits
from veto.auto.watch import judge
from veto.state.base import CallStats

LIMITS = AutoLimits.parse({"ceilings": {"amount": 300}})  # 0.2 error rate, 0.3 shift, 20 calls


def _stats(
    allow: int = 0, hold: int = 0, block: int = 0, reported: int = 0, failed: int = 0
) -> CallStats:
    mix = {"allow": allow, "require_approval": hold, "block": block}
    mix = {k: v for k, v in mix.items() if v}
    return CallStats(sum(mix.values()), mix, reported, failed)


def test_error_rate_over_limit_is_trouble() -> None:
    v = judge(_stats(allow=50), _stats(allow=50, reported=25, failed=10), LIMITS)
    assert v.trouble is not None and "40%" in v.trouble and "20%" in v.trouble
    assert v.judged and v.numbers["error_rate"] == 0.4 and v.numbers["reported"] == 25


def test_error_rate_at_limit_is_fine() -> None:
    v = judge(_stats(allow=50), _stats(allow=50, reported=25, failed=5), LIMITS)
    assert v.trouble is None and v.judged


def test_too_few_results_to_judge_errors() -> None:
    v = judge(_stats(allow=5), _stats(allow=5, reported=19, failed=19), LIMITS)
    assert v.trouble is None and not v.judged and v.numbers["error_rate"] is None


def test_mix_shift_over_limit_is_trouble() -> None:
    v = judge(_stats(allow=80, hold=20), _stats(allow=20, hold=80), LIMITS)
    assert v.trouble is not None and "0.6" in v.trouble
    assert v.numbers["mix_shift"] == 0.6


def test_mix_shift_needs_both_windows() -> None:
    v = judge(_stats(allow=5), _stats(allow=100), LIMITS)
    assert v.trouble is None and not v.judged and v.numbers["mix_shift"] is None
    v = judge(_stats(allow=100), _stats(allow=5), LIMITS)
    assert v.trouble is None and not v.judged


def test_no_traffic_is_not_trouble() -> None:
    v = judge(_stats(), _stats(), LIMITS)
    assert v.trouble is None and not v.judged
    assert v.numbers["calls_before"] == 0 and v.numbers["calls_after"] == 0


def test_judged_when_either_check_could_run() -> None:
    quiet = judge(_stats(allow=100), _stats(allow=100), LIMITS)
    assert quiet.judged and quiet.trouble is None and quiet.numbers["mix_shift"] == 0
    errors_only = judge(_stats(), _stats(reported=30, failed=0), LIMITS)
    assert errors_only.judged and errors_only.numbers["error_rate"] == 0
