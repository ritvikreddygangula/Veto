"""Read an admin's sentence into scope conditions, with the model never trusted (D-050).

Only for decisions made with scope `suggest`, which carry a reason but no conditions. The model
sees the sentence and the names and kinds of the call's arguments, never their values. Whatever
it answers is checked against the call the admin actually decided: it can only describe a
category that call belongs to, and nothing it writes becomes part of a rule except through
the same `Conditions` fields an admin can set by hand.
"""

from __future__ import annotations

import json
import math
from typing import Any

from veto.assist.llm import MAX_ANSWER_CHARS, LlmClient
from veto.feedback import Conditions, _same, conditions_hold, parse_conditions
from veto.learn.scope import NAME, SAFE_STRING

MAX_FIELDS = 5
_KEYS = frozenset({"arg_max", "arg_equals"})

SYSTEM = (
    "An admin approved a tool call and wrote a sentence saying which calls like it are fine. "
    "Turn the sentence into limits on the call's arguments. Reply with only one JSON object: "
    '{"arg_max": {FIELD: NUMBER}, "arg_equals": {FIELD: VALUE}}. '
    "Use only the argument names you are given. arg_max is a ceiling for a number field; "
    "arg_equals pins a field to one value. Leave a key out when the sentence does not say it."
)


def _kind(value: Any) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    return "string" if isinstance(value, str) else "other"


def _prompt(row: dict[str, Any]) -> str:
    raw = row.get("args")
    args: dict[str, Any] = raw if isinstance(raw, dict) else {}
    fields = ", ".join(f"{name} ({_kind(v)})" for name, v in sorted(args.items()))
    return f"Sentence: {row.get('reason', '')}\nArgument names: {fields}"


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def read_reason(client: LlmClient, row: dict[str, Any]) -> Conditions | None:
    """Conditions from the row's reason, or None when the model's answer cannot be used."""
    args = row.get("args")
    reason = row.get("reason")
    if not isinstance(args, dict) or not isinstance(reason, str) or not reason.strip():
        return None
    try:
        answer = client.complete(SYSTEM, _prompt(row))
    except Exception:  # a down or slow model must never stop `generate`
        return None
    if not isinstance(answer, str) or len(answer) > MAX_ANSWER_CHARS:
        return None
    try:
        obj = json.loads(answer)
    except ValueError:
        return None
    if not isinstance(obj, dict) or not set(obj) <= _KEYS or not obj:
        return None
    ceilings, pins = obj.get("arg_max", {}), obj.get("arg_equals", {})
    if not isinstance(ceilings, dict) or not isinstance(pins, dict):
        return None
    if (not ceilings and not pins) or len(ceilings) + len(pins) > MAX_FIELDS:
        return None
    if not all(NAME.fullmatch(str(n)) for n in (*ceilings, *pins)):
        return None  # a rule clause is built from these names, so they must be plain names
    for name, ceiling in ceilings.items():
        own = args.get(name)
        if not _number(ceiling) or not _number(own) or ceiling < own:
            return None
    for name, wanted in pins.items():
        if name not in args or not _same(args[name], wanted):
            return None
        if isinstance(wanted, str) and not SAFE_STRING.fullmatch(wanted):
            return None  # a rule clause is built from this text, so it must be plain text
    try:
        conditions = parse_conditions(obj)
    except ValueError:
        return None
    if conditions.empty or conditions_hold(conditions, args, str(row.get("agent_id") or "")):
        return None
    return conditions
