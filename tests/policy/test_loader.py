from pathlib import Path

import pytest

from veto.policy import PolicyError, load_policies

GOOD = """\
version: 1
policies:
  - id: first
    description: the first one
    tools: [issue_refund]
    effect: block
    violation: 'call.args.amount > 100.0'
    message: too much
  - id: second
    tools: ["*"]
    effect: warn
    violation: 'true'
    message: heads up
    on_error: ignore
"""


def write(path: Path, text: str) -> Path:
    path.write_text(text)
    return path


def one_policy(**overrides: str) -> str:
    fields = {
        "id": "p1",
        "tools": "[t]",
        "effect": "block",
        "violation": "'true'",
        "message": "m",
    }
    fields.update(overrides)
    body = "\n".join(f"    {k}: {v}" for k, v in fields.items())
    return "version: 1\npolicies:\n  -\n" + body + "\n"


def test_loads_single_file(tmp_path: Path) -> None:
    f = write(tmp_path / "p.yaml", GOOD)
    ps = load_policies(f)
    assert [p.id for p in ps.policies] == ["first", "second"]
    first, second = ps.policies
    assert first.description == "the first one"
    assert first.tools == ("issue_refund",)
    assert isinstance(first.tools, tuple)
    assert first.effect == "block"
    assert first.violation == "call.args.amount > 100.0"
    assert first.message == "too much"
    assert first.on_error == "violate"
    assert first.source == str(f)
    assert second.description == ""
    assert second.on_error == "ignore"


def test_loads_directory_in_sorted_order(tmp_path: Path) -> None:
    write(tmp_path / "b.yaml", GOOD.replace("first", "b1").replace("second", "b2"))
    write(tmp_path / "a.yml", GOOD.replace("first", "a1").replace("second", "a2"))
    write(tmp_path / "README.md", "not yaml: [")
    ps = load_policies(tmp_path)
    assert [p.id for p in ps.policies] == ["a1", "a2", "b1", "b2"]


@pytest.mark.parametrize(
    "content",
    [
        "",
        "- 1\n",
        "version: 2\npolicies: []\n",
        "version: 1\npolicies: null\n",
        one_policy(tools="issue_refund"),
        one_policy(tools="[]"),
        one_policy(effect="deny"),
    ],
    ids=[
        "empty",
        "list",
        "bad-version",
        "null-policies",
        "tools-string",
        "tools-empty",
        "bad-effect",
    ],
)
def test_rejects_wrong_shapes(tmp_path: Path, content: str) -> None:
    f = write(tmp_path / "p.yaml", content)
    with pytest.raises(PolicyError) as exc:
        load_policies(f)
    assert exc.value.file == str(f)


def test_empty_policy_list_is_allowed(tmp_path: Path) -> None:
    ps = load_policies(write(tmp_path / "p.yaml", "version: 1\npolicies: []\n"))
    assert ps.policies == ()


def test_rejects_bad_id(tmp_path: Path) -> None:
    with pytest.raises(PolicyError) as exc:
        load_policies(write(tmp_path / "p.yaml", one_policy(id="Bad ID")))
    assert "id" in exc.value.reason


def test_rejects_unknown_key(tmp_path: Path) -> None:
    text = one_policy().replace("effect: block", "efect: block")
    with pytest.raises(PolicyError) as exc:
        load_policies(write(tmp_path / "p.yaml", text))
    assert "efect" in exc.value.reason
    assert exc.value.policy_id == "p1"


def test_rejects_empty_message(tmp_path: Path) -> None:
    with pytest.raises(PolicyError) as exc:
        load_policies(write(tmp_path / "p.yaml", one_policy(message="''")))
    assert "message" in exc.value.reason


def test_rejects_bad_on_error(tmp_path: Path) -> None:
    with pytest.raises(PolicyError) as exc:
        load_policies(write(tmp_path / "p.yaml", one_policy(on_error="explode")))
    assert "on_error" in exc.value.reason


def test_duplicate_id_across_files_names_both(tmp_path: Path) -> None:
    a = write(tmp_path / "a.yaml", one_policy())
    b = write(tmp_path / "b.yaml", one_policy())
    with pytest.raises(PolicyError) as exc:
        load_policies(tmp_path)
    assert exc.value.file == str(b)
    assert str(a) in str(exc.value)
    assert str(b) in str(exc.value)


def test_invalid_yaml_names_file(tmp_path: Path) -> None:
    f = write(tmp_path / "p.yaml", "version: 1\npolicies: [\n")
    with pytest.raises(PolicyError) as exc:
        load_policies(f)
    assert exc.value.file == str(f)
    assert exc.value.reason.startswith("invalid YAML: ")
    assert "\n" not in exc.value.reason


def test_missing_path(tmp_path: Path) -> None:
    with pytest.raises(PolicyError) as exc:
        load_policies(tmp_path / "nope")
    assert exc.value.reason == "not found"


def test_empty_directory(tmp_path: Path) -> None:
    with pytest.raises(PolicyError) as exc:
        load_policies(tmp_path)
    assert exc.value.file == str(tmp_path)
    assert exc.value.reason == "no .yaml or .yml files"


def test_error_str_format() -> None:
    assert str(PolicyError("p.yaml", "x", "bad")) == "p.yaml: policy x: bad"
    assert str(PolicyError("p.yaml", None, "bad")) == "p.yaml: bad"
