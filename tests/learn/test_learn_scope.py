import pytest

from veto.learn.scope import Scope, fact_leaves, scope_clause, scope_matches

FULL = Scope(
    "issue_refund",
    equals={"category": "damaged"},
    maximum={"amount": 300.0},
    facts={"claim.verified": True},
)


def test_a_full_scope_is_one_clause() -> None:
    assert scope_clause(FULL, include_tool=False) == (
        "has(call.args.amount) && call.args.amount <= 300.0"
        ' && has(call.args.category) && call.args.category == "damaged"'
        " && has(context.claim) && has(context.claim.verified)"
        " && context.claim.verified == true"
    )


def test_the_tool_can_be_named() -> None:
    assert scope_clause(FULL, include_tool=True).startswith('call.tool == "issue_refund" && ')


@pytest.mark.parametrize("bad", ['a"b', "a\\b", "a\nb", "é", "x" * 65, ""])
def test_an_unsafe_string_is_refused(bad: str) -> None:
    with pytest.raises(ValueError):
        scope_clause(Scope("t", equals={"k": bad}), include_tool=False)


@pytest.mark.parametrize("bad", ["a b", "a-b", "1a", "a.b", "", "x" * 65, "call.args"])
def test_a_field_name_that_is_not_an_identifier_is_refused(bad: str) -> None:
    with pytest.raises(ValueError):
        scope_clause(Scope("t", maximum={bad: 1.0}), include_tool=False)
    with pytest.raises(ValueError):
        scope_clause(Scope("t", equals={bad: 1}), include_tool=False)


def test_a_fact_path_must_be_names_and_not_too_deep() -> None:
    with pytest.raises(ValueError):
        scope_clause(Scope("t", facts={"a.b.c.d": True}), include_tool=False)
    with pytest.raises(ValueError):
        scope_clause(Scope("t", facts={"a..b": True}), include_tool=False)


def test_an_empty_scope_has_no_clause() -> None:
    with pytest.raises(ValueError):
        scope_clause(Scope("t"), include_tool=False)


def test_a_non_finite_number_is_refused() -> None:
    with pytest.raises(ValueError):
        scope_clause(Scope("t", maximum={"amount": float("inf")}), include_tool=False)


CTX = {"claim": {"verified": True}}
CASES = [
    ("issue_refund", {"amount": 250, "category": "damaged"}, CTX, True),
    ("issue_refund", {"amount": 300, "category": "damaged"}, CTX, True),  # at the ceiling
    ("issue_refund", {"amount": 300.01, "category": "damaged"}, CTX, False),
    ("issue_refund", {"category": "damaged"}, CTX, False),  # missing field
    ("issue_refund", {"amount": 250, "category": "other"}, CTX, False),
    ("issue_refund", {"amount": 250, "category": "damaged"}, {}, False),  # missing fact
    ("issue_refund", {"amount": 250, "category": "damaged"}, {"claim": {"verified": False}}, False),
    ("other_tool", {"amount": 250, "category": "damaged"}, CTX, False),
    ("issue_refund", {"amount": "250", "category": "damaged"}, CTX, False),  # not a number
    ("issue_refund", {"amount": True, "category": "damaged"}, CTX, False),  # bool is not a number
    ("issue_refund", {"amount": 250, "category": "damaged"}, {"claim": {"verified": 1}}, False),
]


@pytest.mark.parametrize(("tool", "args", "context", "expected"), CASES)
def test_scope_matches(tool: str, args: dict, context: dict, expected: bool) -> None:  # type: ignore[type-arg]
    assert scope_matches(FULL, tool, args, context) is expected


def test_one_is_not_true_in_a_value() -> None:
    s = Scope("t", equals={"flag": True})
    assert scope_matches(s, "t", {"flag": True}, {})
    assert not scope_matches(s, "t", {"flag": 1}, {})


def test_json_round_trip() -> None:
    assert Scope.from_json(FULL.to_json()) == FULL


def test_fact_leaves_keep_only_usable_scalars() -> None:
    ctx = {
        "claim": {
            "verified": True,
            "score": 3,
            "tags": ["a"],
            "who": 'x"y',
            "deep": {"a": {"b": 1}},
        },
        "ok": "yes",
        "bad key": 1,
        "nan": float("nan"),
    }
    assert fact_leaves(ctx) == {"claim.verified": True, "claim.score": 3, "ok": "yes"}
