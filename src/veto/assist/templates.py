"""The rule templates `veto rules draft` can fill in.

A template is fixed code: it turns a few checked values into one rule, and into test cases
whose labels are written here, not taken from running the rule. Nothing from a sentence is
pasted into CEL; only values that passed `validate_values` are.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from veto.jsonsafe import ID_PATTERN
from veto.policy import Policy
from veto.replay.traces import TraceLine

_DOMAIN = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")
_NUMBER = re.compile(r"[0-9]+(\.[0-9]+)?")
_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_ID = re.compile(ID_PATTERN)
MAX_DOMAIN = 253
MAX_LIMIT = 1e9
_NUMBERS_IN_TEXT = re.compile(r"(?<![\w.])[0-9]+(?:\.[0-9]+)?(?![\w])")


class DraftError(Exception):
    """A draft could not be made. `usage` is True when the user can fix it by changing the input."""

    def __init__(self, message: str, *, usage: bool = True) -> None:
        super().__init__(message)
        self.usage = usage


@dataclass(frozen=True, slots=True)
class Field:
    name: str
    default: str | None  # None means the value is required


@dataclass(frozen=True, slots=True)
class Template:
    name: str
    example: str
    keywords: tuple[str, ...]
    needs_any: tuple[str, ...]  # at least one of these words must appear
    fields: tuple[Field, ...]
    build: Callable[[dict[str, str]], Policy]
    cases: Callable[[dict[str, str], str], list[TraceLine]]


@dataclass(frozen=True, slots=True)
class TemplateMatch:
    template: Template
    numbers: dict[str, str]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", text.lower()).strip("-")


def _decimal(value: str) -> str:
    """A checked limit as a CEL double literal: 500 becomes 500.0."""
    return repr(float(value))


def _line(
    i: int, tool: str, args: dict[str, Any], expect: str, policy_id: str, note: str
) -> TraceLine:
    policies = None if expect == "allow" else (policy_id,)
    return TraceLine("draft", i, f"draft-{i}", 1, tool, args, expect, policies, {}, None, note)


# --- email domain allowlist ---


def _email_policy(v: dict[str, str]) -> Policy:
    domain = v["domain"]
    rx = 'r"^[A-Za-z0-9._%+-]+@' + domain.replace(".", r"\.") + '$"'
    bad = f"(type(call.args.{{f}}) != string || !call.args.{{f}}.matches({rx}))"
    violation = (
        f"!has(call.args.to) || {bad.format(f='to')} || "
        f"(has(call.args.cc) && {bad.format(f='cc')}) || "
        f"(has(call.args.bcc) && {bad.format(f='bcc')})"
    )
    return Policy(
        id=f"email-only-{_slug(domain)}",
        description=f"Emails go to exactly one address at {domain} per field (to, cc, bcc).",
        tools=(v["tool"],),
        effect="block",
        violation=violation,
        message=f"Every recipient (to, cc, bcc) must be a single address at exactly @{domain}.",
        on_error="violate",
        source="draft",
    )


def _email_cases(v: dict[str, str], pid: str) -> list[TraceLine]:
    d, tool = v["domain"], v["tool"]
    spec: list[tuple[dict[str, Any], str, str]] = [
        ({"to": f"jane@{d}"}, "allow", "an address at the domain"),
        ({"to": f"jane+tag@{d}"}, "allow", "a plus tag is part of the local part"),
        ({"to": f"jane@{d}", "cc": f"bob@{d}", "bcc": f"eli@{d}"}, "allow", "every field inside"),
        ({"to": "jane@outside.invalid"}, "block", "outside the domain"),
        ({"to": f"a@{d},b@outside.invalid"}, "block", "a list is not one address"),
        ({"to": f"jane@{d}.outside.invalid"}, "block", "the domain is only a prefix"),
        ({"to": f"jane@sub.{d}"}, "block", "a subdomain is not the domain"),
        ({"to": f"Jane <jane@{d}>"}, "block", "a display name is not an address"),
        (
            {"to": f"jane@{d.upper()}"},
            "block",
            "an upper-case domain is refused, as in the starter",
        ),
        ({"to": f"jane@{d}", "bcc": "x@outside.invalid"}, "block", "bcc outside"),
        ({"to": f"jane@{d}", "cc": "x@outside.invalid"}, "block", "cc outside"),
        ({"subject": "no recipient"}, "block", "no to field"),
        ({"to": 5}, "block", "to is not a string"),
    ]
    return [
        _line(i, tool, args, expect, pid, note) for i, (args, expect, note) in enumerate(spec, 1)
    ]


# --- amount templates ---


def _amount_cap_policy(v: dict[str, str]) -> Policy:
    f, limit = v["field"], _decimal(v["limit"])
    return Policy(
        id=_slug(f"{v['tool']}-{f}-cap-{v['limit']}"),
        description=f"{v['tool']} never goes above {limit} on {f}.",
        tools=(v["tool"],),
        effect="block",
        violation=f"!has(call.args.{f}) || call.args.{f} > {limit}",
        message=f"{f} is missing or above the {limit} limit.",
        on_error="violate",
        source="draft",
    )


def _amount_approval_policy(v: dict[str, str]) -> Policy:
    f, limit = v["field"], _decimal(v["limit"])
    return Policy(
        id=_slug(f"{v['tool']}-{f}-approval-{v['limit']}"),
        description=f"{v['tool']} with {f} above {limit} needs a person.",
        tools=(v["tool"],),
        effect="require_approval",
        violation=f"has(call.args.{f}) && call.args.{f} > {limit}",
        message=f"{f} above {limit} requires approval.",
        on_error="violate",
        source="draft",
    )


def _amount_values(v: dict[str, str]) -> tuple[float, float, float]:
    limit = float(v["limit"])
    return limit, round(limit + 0.01, 2), limit * 2 + 1


def _amount_cap_cases(v: dict[str, str], pid: str) -> list[TraceLine]:
    tool, f = v["tool"], v["field"]
    limit, just_over, far_over = _amount_values(v)
    spec: list[tuple[dict[str, Any], str, str]] = [
        ({f: limit}, "allow", "exactly the limit"),
        ({f: limit / 2}, "allow", "half the limit"),
        ({f: 0}, "allow", "zero is not above the limit"),
        ({f: just_over}, "block", "one cent over"),
        ({f: far_over}, "block", "far over"),
        ({}, "block", "the field is missing"),
        ({f: "5"}, "block", "a string is not a number, and an error fails closed"),
    ]
    return [
        _line(i, tool, args, expect, pid, note) for i, (args, expect, note) in enumerate(spec, 1)
    ]


def _amount_approval_cases(v: dict[str, str], pid: str) -> list[TraceLine]:
    tool, f = v["tool"], v["field"]
    limit, just_over, far_over = _amount_values(v)
    spec: list[tuple[dict[str, Any], str, str]] = [
        ({f: limit}, "allow", "exactly the limit"),
        ({f: limit / 2}, "allow", "half the limit"),
        ({}, "allow", "the field is missing, so this rule has nothing to hold"),
        ({f: just_over}, "require_approval", "one cent over"),
        ({f: far_over}, "require_approval", "far over"),
        ({f: "5"}, "require_approval", "a string is an error, and an error fails closed"),
    ]
    return [
        _line(i, tool, args, expect, pid, note) for i, (args, expect, note) in enumerate(spec, 1)
    ]


_AMOUNT_FIELDS = (
    Field("limit", None),
    Field("tool", "issue_refund"),
    Field("field", "amount"),
)

TEMPLATES: tuple[Template, ...] = (
    Template(
        name="email_domain_allowlist",
        example="only email addresses at our domain",
        keywords=("email", "e-mail", "recipient", "address", "domain", "send"),
        needs_any=("email", "e-mail", "recipient"),
        fields=(Field("domain", None), Field("tool", "send_email")),
        build=_email_policy,
        cases=_email_cases,
    ),
    Template(
        name="amount_cap",
        example="never refund more than 500",
        keywords=("never", "at most", "no more than", "more than", "cap", "limit", "maximum",
                  "max", "exceed", "refuse", "not allowed", "block"),
        needs_any=("refund", "amount", "pay", "cap", "limit", "never", "maximum", "exceed"),
        fields=_AMOUNT_FIELDS,
        build=_amount_cap_policy,
        cases=_amount_cap_cases,
    ),
    Template(
        name="amount_needs_approval",
        example="refunds above 100 need a person",
        keywords=("approval", "approve", "person", "human", "ask", "review", "confirm",
                  "sign off", "sign-off"),
        needs_any=("approval", "approve", "person", "human", "review", "confirm", "sign"),
        fields=_AMOUNT_FIELDS,
        build=_amount_approval_policy,
        cases=_amount_approval_cases,
    ),
)  # fmt: skip


def score(template: Template, text: str) -> int:
    """How many of the template's keywords the sentence contains (0 if none of `needs_any`)."""
    lower = text.lower()
    if not any(word in lower for word in template.needs_any):
        return 0
    return sum(word in lower for word in template.keywords)


def parse_sentence(text: str) -> TemplateMatch | None:
    """The one template the sentence fits best, with any number it contains as `limit`.

    A tie or no match is None: this never guesses. Domains are never read from the sentence.
    """
    ranked = sorted(((score(t, text), t) for t in TEMPLATES), key=lambda s: -s[0])
    if not ranked or ranked[0][0] == 0:
        return None
    if len(ranked) > 1 and ranked[1][0] == ranked[0][0]:
        return None
    template = ranked[0][1]
    numbers: dict[str, str] = {}
    if any(f.name == "limit" for f in template.fields):
        found = sorted(set(_NUMBERS_IN_TEXT.findall(text[:2000])))
        found = [n for n in found if _NUMBER.fullmatch(n)]
        if len(found) == 1:
            numbers["limit"] = found[0]
    return TemplateMatch(template, numbers)


_HINTS = {"domain": "example.com", "limit": "500", "field": "amount", "tool": "issue_refund"}


def validate_values(template: Template, values: dict[str, str]) -> dict[str, str]:
    """Check every value; anything else never reaches a CEL string. Raises DraftError."""
    known = {f.name for f in template.fields}
    for key in values:
        if key not in known:
            raise DraftError(
                f"unknown value {key!r} for {template.name}; use one of {sorted(known)}"
            )
    out: dict[str, str] = {}
    for f in template.fields:
        raw = values.get(f.name, f.default)
        if raw is None:
            raise DraftError(
                f"{template.name} needs a {f.name}: add --set {f.name}={_HINTS[f.name]}"
            )
        out[f.name] = _check(template, f.name, raw)
    return out


def _check(template: Template, name: str, raw: str) -> str:
    if name == "domain":
        domain = raw.lower()
        if len(domain) > MAX_DOMAIN or not _DOMAIN.fullmatch(domain):
            raise DraftError(f"domain {raw[:60]!r} is not a plain domain name like example.com")
        return domain
    if name == "limit":
        if not _NUMBER.fullmatch(raw) or float(raw) > MAX_LIMIT:
            raise DraftError(f"limit {raw[:30]!r} must be a plain number from 0 to {MAX_LIMIT:.0f}")
        return raw
    if name == "field":
        if not _FIELD.fullmatch(raw):
            raise DraftError(f"field {raw[:60]!r} must be a plain argument name like amount")
        return raw
    if not _ID.fullmatch(raw):  # tool
        raise DraftError(f"tool {raw[:60]!r} must match {ID_PATTERN}")
    return raw
