"""`veto rules doctor` and `veto rules draft`: the rule assistant's command line."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any

from veto.assist.doctor import Finding, diagnose, unused_rules
from veto.assist.sample import stored_sample, traces_sample
from veto.assist.suggest import NoFix, Suggestion
from veto.policy import PolicyError, PolicySet, load_policies
from veto.replay.traces import TraceError, TraceLine
from veto.state.base import CallRecord

DEFAULT_POLICIES = "./policies"
DEFAULT_TRACES = "./testdata/traces"


def add_parser(sub: Any) -> None:
    """Register `rules` and its subcommands on the main parser."""
    rules = sub.add_parser("rules", help="help with writing and fixing rules")
    actions = rules.add_subparsers(dest="rules_command", required=True)
    doctor = actions.add_parser("doctor", help="report rules that never fire, error or overlap")
    doctor.add_argument("--policies", default=os.environ.get("VETO_POLICIES") or DEFAULT_POLICIES)
    doctor.add_argument("--traces", default=None, help="a .jsonl file or a directory")
    doctor.add_argument(
        "--database-url",
        default=os.environ.get("VETO_DATABASE_URL") or None,
        help="also read the stored calls (needed to spot rules people always approve)",
    )
    doctor.add_argument("--json", action="store_true", help="print one JSON object")


def run_rules(args: argparse.Namespace) -> int:
    if args.rules_command == "doctor":
        return _doctor(args.policies, args.traces, args.database_url, args.json)
    raise AssertionError(args.rules_command)  # pragma: no cover


def _fail(command: str, message: str, code: int = 2) -> int:
    print(f"veto rules {command}: {message}", file=sys.stderr)
    return code


async def _read_stored(database_url: str) -> list[CallRecord]:
    from veto.state.postgres import PostgresStore

    store = PostgresStore(database_url, min_size=1, max_size=1, open_timeout=3.0, connect_timeout=2)
    await store.open()
    try:
        return await store.list_calls()
    finally:
        await store.close()


def _doctor(
    policies_path: str, traces_path: str | None, database_url: str | None, as_json: bool
) -> int:
    try:
        policies: PolicySet = load_policies(policies_path)
    except PolicyError as exc:
        return _fail("doctor", str(exc))
    sources: list[str] = []
    sample: list[TraceLine] = []
    stored: list[CallRecord] | None = None
    try:
        if traces_path is not None or database_url is None:
            path = traces_path or DEFAULT_TRACES
            sample += traces_sample(path)
            sources.append(f"traces: {path}")
    except TraceError as exc:
        return _fail("doctor", str(exc))
    if database_url is not None:
        try:
            stored = asyncio.run(_read_stored(database_url))
        except Exception as exc:  # the driver may echo the URL, so name only the kind of error
            return _fail("doctor", f"cannot read stored calls ({type(exc).__name__})", 1)
        sample += stored_sample(stored)
        sources.append(f"stored calls: postgres ({len(stored)})")
    try:
        findings = diagnose(policies, sample, stored=stored)
    except ValueError as exc:
        return _fail("doctor", str(exc))
    unused = unused_rules(policies, sample)
    render = _render_json if as_json else _render_text
    print(render(policies, sources, len(sample), findings, unused))
    return 1 if findings else 0


def _summary(findings: list[Finding], calls: int) -> str:
    rules = len({f.policy_id for f in findings})
    noun = "finding" if len(findings) == 1 else "findings"
    return f"{len(findings)} {noun} in {rules} rules over {calls} calls"


def _render_text(
    policies: PolicySet, sources: list[str], calls: int, findings: list[Finding], unused: list[str]
) -> str:
    lines = [f"sources: {'; '.join(sources)}", ""]
    for f in findings:
        lines += [f"[{f.kind}] {f.policy_id}", f"  {f.explanation}"]
        if f.fix is not None:
            before = next(p for p in policies.policies if p.id == f.policy_id).violation
            lines += [
                "  fix:",
                f"    before: {before}",
                f"    after:  {f.fix.policy.violation}",
                f"    gate: ok, {len(f.fix.report.changes)} decisions change",
            ]
        lines.append("")
    lines += [f"no traffic: {rid} (no calls to its tools in this sample)" for rid in unused]
    if unused:
        lines.append("")
    lines.append(_summary(findings, calls))
    return "\n".join(lines)


def _render_json(
    policies: PolicySet, sources: list[str], calls: int, findings: list[Finding], unused: list[str]
) -> str:
    out = []
    for f in findings:
        fix = None
        if f.fix is not None:
            fix = {
                "violation": f.fix.policy.violation,
                "gate_ok": f.fix.report.ok,
                "changes": len(f.fix.report.changes),
            }
        out.append(
            {
                "kind": f.kind,
                "policy_id": f.policy_id,
                "explanation": f.explanation,
                "evidence": f.evidence,
                "fix": fix,
            }
        )
    payload = {"sources": sources, "calls": calls, "findings": out, "unused_rules": unused}
    return json.dumps(payload, indent=2, allow_nan=False)


def render_suggestions(results: list[Suggestion | NoFix]) -> str:
    """The `suggestions:` section of `veto test --suggest`."""
    if not results:
        return "nothing to fix"
    lines = ["suggestions:"]
    for i, r in enumerate(results, start=1):
        g = r.group
        lines.append(f"  [{i}] {g.tool}: expected {g.expected}, got {g.got} ({len(g.steps)} calls)")
        if isinstance(r, NoFix):
            lines.append(f"      no fix: {r.reason}")
            continue
        remaining = r.report.summary.mismatches if r.report.summary else 0
        lines += [
            f"      change {r.policy_id} ({r.change}):",
            f"        before: {r.before}",
            f"        after:  {r.after}",
            f"      fixes {r.fixes} of {r.group_size}; breaks nothing else; {remaining} wrong "
            "answers remain in all",
            "      the rule's message was not changed. The clause comes from the arguments in "
            "your traces: check it against calls they do not cover.",
        ]
    return "\n".join(lines)


def suggestions_json(results: list[Suggestion | NoFix]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in results:
        item: dict[str, Any] = {
            "tool": r.group.tool,
            "expected": r.group.expected,
            "got": r.group.got,
            "calls": len(r.group.steps),
        }
        if isinstance(r, NoFix):
            item["no_fix"] = r.reason
        else:
            item |= {
                "policy_id": r.policy_id,
                "change": r.change,
                "before": r.before,
                "after": r.after,
                "fixes": r.fixes,
                "group_size": r.group_size,
                "remaining_mismatches": r.report.summary.mismatches if r.report.summary else 0,
            }
        out.append(item)
    return out
