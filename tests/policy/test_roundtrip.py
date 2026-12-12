import pytest

from veto.policy import dump_policies, load_policies, parse_policies
from veto.policy.models import Policy

LOCKED = Policy(
    id="locked-one",
    description="Multi\nline description.",
    tools=("a", "b"),
    effect="require_approval",
    violation="call.args.x > 1 &&\n  call.args.y == 'it''s'",
    message='Why: "quoted" and #hash',
    on_error="ignore",
    source="x",
    locked=True,
)


@pytest.mark.parametrize(
    "source", ["policies", "testdata/fixtures/doctor/planted.yaml", "testdata/fixtures/pre_gap_fix"]
)
def test_dump_then_parse_gives_the_same_rules(source: str) -> None:
    rules = load_policies(source).policies
    again = parse_policies(dump_policies(rules)).policies
    assert [(*_key(p),) for p in again] == [(*_key(p),) for p in rules]


def test_locked_and_awkward_text_survive() -> None:
    again = parse_policies(dump_policies([LOCKED])).policies
    assert _key(again[0]) == _key(LOCKED)
    assert again[0].locked is True


def test_locked_is_written_only_when_set() -> None:
    plain = Policy("p", "", ("t",), "block", "true", "m", "violate", "x")
    assert "locked" not in dump_policies([plain])
    assert "locked: true" in dump_policies([LOCKED])


def _key(p: Policy) -> tuple[object, ...]:
    return (p.id, p.description, p.tools, p.effect, p.violation, p.message, p.on_error, p.locked)
