"""A rule's `fix` reaches the model as a next step, and an answer without one still works."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fakes import FakeServer, respond, violation

from veto_guard import ApprovalRequired, Veto, VetoBlocked
from veto_guard.client import Fix

MakeVeto = Callable[..., Veto]
BOTH = {"tool": "lookup_order", "hint": "Look up this order first."}


def _stop(server: FakeServer, make_veto: MakeVeto, decision: str, *fixes: Any) -> Any:
    vs = [violation(f"p{i}", f"Reason {i}", fix=f) for i, f in enumerate(fixes)]
    server.checks = [respond(decision, violations=vs)]
    return make_veto().run("r").check("issue_refund", {"amount": 5})


def test_fix_is_parsed_and_absent_fix_is_none(make_veto: MakeVeto, server: FakeServer) -> None:
    d = _stop(server, make_veto, "block", BOTH, None, {"hint": "Ask the user."})
    assert [v.fix for v in d.violations] == [
        Fix(tool="lookup_order", hint="Look up this order first."),
        None,
        Fix(hint="Ask the user."),
    ]


@pytest.mark.parametrize("garbage", ["text", 5, [], {"tool": 5}, {"tool": "", "hint": ""}])
def test_a_malformed_fix_is_ignored_not_fatal(
    make_veto: MakeVeto, server: FakeServer, garbage: Any
) -> None:
    d = _stop(server, make_veto, "block", garbage)
    assert d.violations[0].fix is None and d.decision == "block"


def _blocked(server: FakeServer, make_veto: MakeVeto, *fixes: Any) -> VetoBlocked:
    d = _stop(server, make_veto, "block", *fixes)
    return VetoBlocked(d.violations, d.call_id, "issue_refund")


def test_for_model_names_the_next_step_for_tool_and_hint(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    text = _blocked(server, make_veto, BOTH).for_model()
    assert "Next step: call lookup_order. Look up this order first." in text
    assert "Take the next step, then try again" in text
    assert "do not retry the same call" not in text


def test_for_model_with_only_a_tool_or_only_a_hint(make_veto: MakeVeto, server: FakeServer) -> None:
    assert (
        "Next step: call lookup_order."
        in _blocked(server, make_veto, {"tool": "lookup_order"}).for_model()
    )
    assert (
        "Next step: Ask the user for the order id."
        in _blocked(server, make_veto, {"hint": "Ask the user for the order id."}).for_model()
    )


def test_without_a_fix_the_text_is_what_it_was(make_veto: MakeVeto, server: FakeServer) -> None:
    text = _blocked(server, make_veto, None).for_model()
    assert "Next step" not in text and "do not retry the same call" in text


def test_the_same_fix_on_two_violations_is_said_once(
    make_veto: MakeVeto, server: FakeServer
) -> None:
    text = _blocked(server, make_veto, BOTH, BOTH).for_model()
    assert text.count("Next step") == 1


def test_a_held_call_keeps_do_not_retry(make_veto: MakeVeto, server: FakeServer) -> None:
    d = _stop(server, make_veto, "require_approval", BOTH)
    text = ApprovalRequired(d.violations, d.call_id, "issue_refund").for_model()
    assert "Next step: call lookup_order." in text and "not retry it" in text


def test_the_guard_decorator_raises_with_the_fix(make_veto: MakeVeto, server: FakeServer) -> None:
    server.checks = [respond("block", violations=[violation(fix=BOTH)])]

    @make_veto().run("r").guard
    def issue_refund(amount: float) -> None: ...

    with pytest.raises(VetoBlocked) as info:
        issue_refund(5)
    assert "Next step: call lookup_order" in info.value.for_model()
