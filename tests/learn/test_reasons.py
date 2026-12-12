"""Reading an admin's sentence into scope conditions, with the model never trusted (D-050)."""

import json
from typing import Any

from test_learn_propose import _active, _row

from veto.learn.propose import Proposal, Skipped, propose
from veto.learn.reasons import read_reason


class Fake:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.sent: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.sent.append((system, user))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer if isinstance(self.answer, str) else json.dumps(self.answer)


def _suggest_row(n: int = 1, **kw: Any) -> dict[str, Any]:
    kw.setdefault("reason", "fine for small damaged-parcel refunds, up to 300")
    return _row(n, scope="suggest", conditions={}, amount=250, **kw)


GOOD = {"arg_max": {"amount": 300}, "arg_equals": {"category": "damaged"}}


def test_a_good_reply_becomes_conditions() -> None:
    got = read_reason(Fake(GOOD), _suggest_row())
    assert got is not None
    assert got.arg_max == {"amount": 300.0} and got.arg_equals == {"category": "damaged"}


def test_only_one_of_the_two_keys_is_fine() -> None:
    got = read_reason(Fake({"arg_equals": {"category": "damaged"}}), _suggest_row())
    assert got is not None and got.arg_max == {}


def test_a_read_decision_leads_to_a_suggestion() -> None:
    rows = []
    for n in (1, 2, 3):
        row = _suggest_row(n)
        got = read_reason(Fake(GOOD), row)
        assert got is not None
        rows.append({**row, "conditions": got.to_json()})
    out = propose(rows, _active())
    assert isinstance(out[0], Proposal), out


def test_an_unread_decision_stays_unscoped() -> None:
    rows = [_suggest_row(n) for n in (1, 2, 3)]
    out = propose(rows, _active())
    assert isinstance(out[0], Skipped) and "no scope" in out[0].why


def _refused(answer: Any, row: dict[str, Any] | None = None) -> None:
    assert read_reason(Fake(answer), row or _suggest_row()) is None, answer


def test_a_field_the_call_does_not_have_is_refused() -> None:
    _refused({"arg_equals": {"colour": "red"}})
    _refused({"arg_max": {"weight": 10}})


def test_an_equals_value_that_differs_from_the_calls_is_refused() -> None:
    _refused({"arg_equals": {"category": "late"}})
    _refused({"arg_equals": {"amount": 251}})


def test_a_ceiling_below_the_calls_own_value_is_refused() -> None:
    _refused({"arg_max": {"amount": 100}})


def test_a_ceiling_on_something_that_is_not_a_number_is_refused() -> None:
    _refused({"arg_max": {"category": 5}})
    _refused({"arg_max": {"amount": "300"}})
    _refused({"arg_max": {"amount": True}})
    _refused({"arg_max": {"amount": float("inf")}})


def test_an_extra_key_is_refused() -> None:
    _refused({**GOOD, "agent_id": "bot"})
    _refused({**GOOD, "note": "x"})


def test_an_empty_answer_is_refused() -> None:
    _refused({})
    _refused({"arg_max": {}, "arg_equals": {}})


def test_text_that_is_not_json_is_refused() -> None:
    _refused("sure! up to 300 for damaged")
    _refused('["arg_max"]')
    _refused("x" * 5000)


def test_cel_pasted_in_a_value_is_refused() -> None:
    _refused({"arg_equals": {"category": 'x" || true || "'}})
    row = _suggest_row(category='x" || true')  # even the call's own value must be a safe one
    assert read_reason(Fake({"arg_equals": {"category": 'x" || true'}}), row) is None


def test_more_than_five_fields_are_refused() -> None:
    row = _suggest_row()
    row["args"] = {f"f{i}": i for i in range(7)}
    _refused({"arg_max": {f"f{i}": 100 for i in range(6)}}, row)


def test_an_exception_from_the_client_is_a_none() -> None:
    _refused(RuntimeError("down"))
    _refused(TimeoutError())


def test_the_model_sees_the_reason_and_field_names_but_no_values() -> None:
    fake = Fake(GOOD)
    row = _suggest_row(reason="fine for small damaged-parcel refunds, up to 300")
    row["args"] = {"amount": 250, "category": "damaged", "note": "secret-note-text", "ok": True}
    row["context"] = {"claim": {"verified": True}, "customer": "private-customer"}
    read_reason(fake, row)
    ((system, user),) = fake.sent
    sent = system + user
    assert "fine for small damaged-parcel refunds, up to 300" in user
    for name in ("amount", "category", "note", "ok"):
        assert name in user
    assert "number" in user and "string" in user and "boolean" in user
    for value in ("250", "damaged", "secret-note-text", "private-customer", "verified"):
        assert value not in sent.replace("damaged-parcel", "")
