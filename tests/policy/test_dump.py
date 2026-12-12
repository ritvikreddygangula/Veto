from dataclasses import replace
from pathlib import Path

from veto.policy import Policy, build_policy_set, dump_policies, load_policies, policy_to_yaml


def _fields(p: Policy) -> tuple[object, ...]:
    return (p.id, p.description, p.tools, p.effect, p.violation, p.message, p.on_error)


def test_round_trip_of_the_starter_policies(tmp_path: Path) -> None:
    original = load_policies("policies")
    out = tmp_path / "dumped.yaml"
    out.write_text(dump_policies(original.policies))
    again = load_policies(out)
    assert [_fields(p) for p in again.policies] == [_fields(p) for p in original.policies]


def test_multiline_and_special_characters_survive(tmp_path: Path) -> None:
    tricky = Policy(
        id="tricky",
        description="line one\nline two: with a colon, # and 'quotes'",
        tools=("a", "b"),
        effect="require_approval",
        violation='!call.args.to.matches(r"^[a-z]+@example\\.com$") || "ünï\\\\" == \'x\'',
        message='say "hi": 100% # not a comment',
        on_error="violate",
        source="x",
    )
    out = tmp_path / "t.yaml"
    out.write_text(dump_policies([tricky]))
    (back,) = load_policies(out).policies
    assert _fields(back) == _fields(tricky)


def test_on_error_is_written_only_when_not_default() -> None:
    base = load_policies("policies").policies[0]
    assert "on_error" not in policy_to_yaml(base)
    assert "on_error: ignore" in policy_to_yaml(replace(base, on_error="ignore"))


def test_build_policy_set_version_changes_with_any_field() -> None:
    base = load_policies("policies").policies
    version = build_policy_set(base).version
    assert version.startswith("sha256:") and len(version) == len("sha256:") + 12
    assert build_policy_set(base).version == version
    for change in (
        {"message": "other"},
        {"violation": "false"},
        {"effect": "warn"},
        {"tools": ("x",)},
        {"id": "renamed"},
        {"description": "d"},
        {"on_error": "ignore"},
    ):
        changed = [replace(base[0], **change), *base[1:]]
        assert build_policy_set(changed).version != version, change


def test_policy_to_yaml_is_a_single_list_item() -> None:
    text = policy_to_yaml(load_policies("policies").policies[0])
    assert text.startswith("  - id: refund-requires-order-lookup\n")
    assert all(line.startswith("    ") or line.startswith("  - ") for line in text.splitlines())
    assert text.endswith("\n")
