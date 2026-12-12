from veto.policy import build_policy_set
from veto.policy.diff import RuleChange, diff_policies, locked_changes
from veto.policy.models import Policy


def _p(pid: str, effect: str = "block", violation: str = "true", locked: bool = False) -> Policy:
    return Policy(pid, "", ("t",), effect, violation, "m", "violate", "x", locked)  # type: ignore[arg-type]


def _set(*rules: Policy):  # type: ignore[no-untyped-def]
    return build_policy_set(list(rules))


def test_identical_sets_have_no_differences() -> None:
    assert diff_policies(_set(_p("a"), _p("b")), _set(_p("a"), _p("b"))) == []


def test_added_removed_and_changed_rules_are_listed_in_that_order_by_id() -> None:
    old = _set(_p("gone"), _p("kept"), _p("moves", effect="block"))
    new = _set(_p("kept"), _p("moves", effect="warn", violation="false"), _p("fresh"))
    assert diff_policies(old, new) == [
        RuleChange("gone", "removed", (), False),
        RuleChange("moves", "changed", ("effect", "violation"), False),
        RuleChange("fresh", "added", (), False),
    ]


def test_only_an_old_locked_rule_marks_its_change_locked() -> None:
    old = _set(_p("a", locked=True), _p("b"))
    new = _set(_p("a", violation="false", locked=True), _p("b", violation="false"))
    changes = {c.rule_id: c for c in diff_policies(old, new)}
    assert changes["a"].locked and not changes["b"].locked


def test_locked_changes_lists_removed_altered_and_unlocked_rules() -> None:
    old = _set(_p("a", locked=True), _p("b", locked=True), _p("c", locked=True), _p("free"))
    new = _set(_p("b", violation="false", locked=True), _p("c"), _p("free", violation="false"))
    assert locked_changes(old, new) == ["a", "b", "c"]


def test_locked_changes_ignores_additions_unlocked_edits_and_untouched_locked_rules() -> None:
    old = _set(_p("a", locked=True), _p("free"))
    new = _set(_p("a", locked=True), _p("free", effect="warn"), _p("new"))
    assert locked_changes(old, new) == []
