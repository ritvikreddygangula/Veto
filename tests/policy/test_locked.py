from pathlib import Path

import pytest

from veto.policy import PolicyError, load_policies, parse_policies

BASE = """\
version: 1
policies:
  - id: a
    tools: [t]
    effect: block
    violation: "true"
    message: "no"
"""


def test_locked_defaults_to_false_and_can_be_set() -> None:
    assert parse_policies(BASE).policies[0].locked is False
    locked = parse_policies(BASE + "    locked: true\n")
    assert locked.policies[0].locked is True


@pytest.mark.parametrize("value", ['"yes"', "1", "null", "[]"])
def test_a_non_boolean_locked_is_refused_naming_the_rule(value: str) -> None:
    with pytest.raises(PolicyError, match="locked") as info:
        parse_policies(BASE + f"    locked: {value}\n")
    assert info.value.policy_id == "a"


def test_parse_policies_gives_the_same_rules_and_version_as_a_file(tmp_path: Path) -> None:
    path = tmp_path / "x.yaml"
    path.write_text(BASE)
    from_file = load_policies(path)
    from_text = parse_policies(BASE, "x.yaml")
    assert from_text.version == from_file.version
    assert [(p.id, p.violation) for p in from_text.policies] == [
        (p.id, p.violation) for p in from_file.policies
    ]


@pytest.mark.parametrize(
    "text",
    [
        "version: 1\npolicies: [",
        "version: 1\npolicies: []\nversion: 1\n",
        "- a\n- b\n",
        BASE + "    colour: red\n",
        BASE + BASE.split("policies:\n")[1],  # the same id twice
        "version: 2\npolicies: []\n",
        "",
    ],
)
def test_a_bad_text_is_a_policy_error(text: str) -> None:
    with pytest.raises(PolicyError):
        parse_policies(text)


def test_text_over_a_mebibyte_is_refused() -> None:
    with pytest.raises(PolicyError, match="too large"):
        parse_policies(BASE + "# " + "x" * (1024 * 1024) + "\n")


def test_a_yaml_alias_bomb_does_not_hang_or_explode() -> None:
    bomb = (
        "version: 1\npolicies: []\nx: &a [1,1,1,1,1,1,1,1,1]\ny: &b [*a,*a,*a,*a,*a,*a,*a,*a,*a]\n"
    )
    parse_policies(bomb)  # unknown top-level keys are ignored; it must simply return
