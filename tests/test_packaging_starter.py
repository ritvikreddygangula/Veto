"""The starter rules ship inside the package, and stay identical to ./policies/starter.yaml."""

from pathlib import Path

from veto.cli import bundled_policies, resolve_policies
from veto.policy import load_policies

REPO = Path(__file__).resolve().parent.parent


def test_bundled_starter_loads_and_has_rules() -> None:
    ps = load_policies(bundled_policies())
    assert {p.id for p in ps.policies} >= {"refund-requires-order-lookup", "refund-amount-cap"}


def test_the_two_copies_of_the_starter_are_identical() -> None:
    # One copy is what the wheel ships, the other is what the repo and the Docker image use.
    assert (bundled_policies() / "starter.yaml").read_bytes() == (
        REPO / "policies" / "starter.yaml"
    ).read_bytes()


def test_resolve_prefers_explicit_then_cwd_then_bundled(tmp_path: Path) -> None:
    explicit = tmp_path / "mine"
    explicit.mkdir()
    assert resolve_policies(str(explicit), tmp_path) == explicit
    assert resolve_policies(None, tmp_path) == bundled_policies()
    (tmp_path / "policies").mkdir()
    assert resolve_policies(None, tmp_path) == tmp_path / "policies"
    assert resolve_policies(str(explicit), tmp_path) == explicit
