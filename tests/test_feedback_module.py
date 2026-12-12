import copy
from typing import Any

import pytest

from veto.feedback import (
    Conditions,
    FeedbackEntry,
    conditions_hold,
    parse_conditions,
    parse_redact_paths,
    redact_args,
)

# --- redaction ---


def test_a_top_level_and_a_nested_key_are_removed_and_the_rest_kept() -> None:
    args = {"amount": 5, "card": {"number": "4111", "last4": "1111"}, "token": "t"}
    out = redact_args(args, ["card.number", "token"])
    assert out == {"amount": 5, "card": {"last4": "1111"}}


def test_a_path_through_a_list_applies_to_every_element() -> None:
    args = {"items": [{"sku": "a", "qty": 1}, {"sku": "b", "qty": 2}, "plain"]}
    assert redact_args(args, ["items.sku"]) == {"items": [{"qty": 1}, {"qty": 2}, "plain"]}


def test_a_missing_path_or_a_path_through_a_scalar_changes_nothing() -> None:
    args = {"a": {"b": 1}, "s": "text"}
    assert redact_args(args, ["x.y", "a.b.c", "s.t"]) == args


def test_the_input_is_not_modified() -> None:
    args = {"card": {"number": "4111"}}
    before = copy.deepcopy(args)
    redact_args(args, ["card.number"])
    assert args == before


def test_paths_are_parsed_from_a_comma_list() -> None:
    assert parse_redact_paths(" card.number, ,customer.email ") == ("card.number", "customer.email")
    assert parse_redact_paths(None) == () and parse_redact_paths("") == ()


@pytest.mark.parametrize("text", ["a..b", ".a", "a.", "x" * 201])
def test_a_bad_redact_path_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="redact"):
        parse_redact_paths(text)


# --- conditions ---


def test_each_kind_of_condition_parses() -> None:
    c = parse_conditions(
        {"arg_max": {"amount": 500}, "arg_equals": {"reason": "damaged"}, "agent_id": "bot"}
    )
    assert c == Conditions({"amount": 500.0}, {"reason": "damaged"}, "bot")
    assert not c.empty
    assert c.to_json() == {
        "arg_max": {"amount": 500.0},
        "arg_equals": {"reason": "damaged"},
        "agent_id": "bot",
    }
    assert parse_conditions({}).empty


@pytest.mark.parametrize(
    "raw",
    [
        [],
        "x",
        {"colour": "red"},
        {"arg_max": {"amount": True}},
        {"arg_max": {"amount": float("nan")}},
        {"arg_max": {"amount": float("inf")}},
        {"arg_max": {"amount": 1e16}},
        {"arg_max": {"amount": "5"}},
        {"arg_max": []},
        {"arg_equals": {"reason": ["a"]}},
        {"arg_equals": {"reason": {"a": 1}}},
        {"arg_equals": {"reason": None}},
        {"arg_equals": {"reason": "x" * 201}},
        {"arg_max": {"bad name": 1}},
        {"arg_max": {"1abc": 1}},
        {"arg_max": {"a" * 65: 1}},
        {"arg_max": {f"a{i}": 1 for i in range(11)}},
        {"arg_equals": {f"a{i}": "x" for i in range(11)}},
        {"agent_id": ""},
        {"agent_id": "x" * 129},
        {"agent_id": 5},
    ],
)
def test_hostile_or_malformed_conditions_are_refused(raw: Any) -> None:
    with pytest.raises(ValueError):
        parse_conditions(raw)


def _c(**kw: Any) -> Conditions:
    return parse_conditions(kw)


def test_a_call_inside_the_conditions_passes_and_equal_to_the_ceiling_passes() -> None:
    c = _c(arg_max={"amount": 500}, agent_id="bot", arg_equals={"reason": "damaged"})
    assert conditions_hold(c, {"amount": 500, "reason": "damaged"}, "bot") is None
    assert conditions_hold(c, {"amount": 20.5, "reason": "damaged"}, "bot") is None


@pytest.mark.parametrize(
    ("args", "agent", "word"),
    [
        ({"amount": 500.01, "reason": "damaged"}, "bot", "amount"),
        ({"reason": "damaged"}, "bot", "amount"),
        ({"amount": "5", "reason": "damaged"}, "bot", "amount"),
        ({"amount": True, "reason": "damaged"}, "bot", "amount"),
        ({"amount": 5, "reason": "late"}, "bot", "reason"),
        ({"amount": 5, "reason": "damaged"}, "other", "agent"),
    ],
)
def test_a_call_outside_the_conditions_fails_with_a_sentence_naming_why(
    args: dict[str, Any], agent: str, word: str
) -> None:
    c = _c(arg_max={"amount": 500}, agent_id="bot", arg_equals={"reason": "damaged"})
    why = conditions_hold(c, args, agent)
    assert why is not None and word in why


def test_true_does_not_equal_one() -> None:
    c = _c(arg_equals={"flag": 1})
    assert conditions_hold(c, {"flag": True}, "a") is not None
    assert conditions_hold(c, {"flag": 1.0}, "a") is None


def test_learnable_is_false_only_for_this_call() -> None:
    def entry(scope: Any) -> FeedbackEntry:
        return FeedbackEntry(
            "c", "r", "a", "t", {}, "v", [], "approved", "dana", "", scope, Conditions({}, {}, None)
        )

    assert not entry("this_call").learnable
    assert entry("category").learnable and entry("suggest").learnable


# --- context redaction (D-042) ---


def test_redact_context_drops_only_context_paths() -> None:
    from veto.feedback import redact_context

    context = {"claim": {"ssn": "1", "verified": True}, "card": {"number": "4"}}
    out = redact_context(context, ["context.claim.ssn", "card.number"])
    assert out == {"claim": {"verified": True}, "card": {"number": "4"}}
    assert context["claim"]["ssn"] == "1"  # the original is untouched


def test_redact_args_ignores_context_paths() -> None:
    args = {"claim": {"ssn": "1"}, "card": {"number": "4"}}
    assert redact_args(args, ["context.claim.ssn", "card.number"]) == {
        "claim": {"ssn": "1"},
        "card": {},
    }
