"""`veto rules doctor` and `veto rules draft`: the rule assistant's command line."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from veto.assist.doctor import Finding, diagnose, unused_rules
from veto.assist.draft import Draft, draft
from veto.assist.llm import LlmClient, OpenAICompatible, fill_with_llm
from veto.assist.sample import stored_sample, traces_sample
from veto.assist.suggest import NoFix, Suggestion
from veto.assist.templates import DraftError
from veto.assist.writer import WriteError, append_rule
from veto.policy import PolicyError, PolicySet, load_policies, policy_to_yaml
from veto.replay.traces import TraceError, TraceLine, load_traces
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

    drafter = actions.add_parser("draft", help="draft a rule from one sentence, and check it")
    drafter.add_argument("sentence", help='for example "only email addresses at our domain"')
    drafter.add_argument(
        "--set",
        dest="values",
        action="append",
        default=[],
        metavar="NAME=VALUE",
        help="a value the sentence does not give (repeatable), such as domain=example.com",
    )
    drafter.add_argument("--template", default=None, help="choose the template yourself")
    drafter.add_argument("--policies", default=os.environ.get("VETO_POLICIES") or DEFAULT_POLICIES)
    drafter.add_argument("--traces", default=DEFAULT_TRACES, help="a .jsonl file or a directory")
    drafter.add_argument(
        "--llm",
        action="store_true",
        help="let a model pick the template and fill values (needs VETO_ASSIST_LLM_URL, "
        "VETO_ASSIST_LLM_MODEL and VETO_ASSIST_LLM_KEY); only the sentence is sent",
    )
    drafter.add_argument("--write-rule", metavar="FILE", help="add the rule to this policy file")
    drafter.add_argument("--write-cases", metavar="FILE", help="save the generated cases here")


def run_rules(args: argparse.Namespace) -> int:
    if args.rules_command == "doctor":
        return _doctor(args.policies, args.traces, args.database_url, args.json)
    if args.rules_command == "draft":
        return _draft(args)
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


def _parse_values(items: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for item in items:
        name, sep, value = item.partition("=")
        if not sep or not name:
            raise DraftError(
                f"--set needs NAME=VALUE, for example --set domain=example.com: {item!r}"
            )
        values[name] = value
    return values


def _case_json(case: TraceLine) -> str:
    obj: dict[str, Any] = {
        "run_id": case.run_id,
        "step": case.step,
        "tool": case.tool,
        "args": case.args,
        "expect": case.expect,
    }
    if case.expect_policies is not None:
        obj["expect_policies"] = list(case.expect_policies)
    if case.note:
        obj["note"] = case.note
    return json.dumps(obj, allow_nan=False)


def _gate_line(result: Draft) -> tuple[str, bool]:
    own = result.own_cases.summary
    existing = result.existing.summary
    assert own is not None and existing is not None
    cases = f"own cases {own.total - own.mismatches}/{own.total} pass"
    seen = (
        f"existing traces {existing.total} steps, {len(result.existing.changes)} decisions change"
    )
    if result.ok:
        return f"gate: {cases}, {seen}", True
    return f"gate: FAILED: {cases}, {seen}", False


def _make_llm() -> LlmClient:
    return OpenAICompatible.from_env()


def _ask_model(sentence: str, chosen: str | None) -> tuple[str | None, dict[str, str]]:
    """The model's template and values, or (None, {}) when its answer cannot be used."""
    client = _make_llm()  # a missing setting is a usage error, so it is not caught here
    try:
        name, values = fill_with_llm(client, sentence)
    except DraftError as exc:
        print(f"veto rules draft: {exc}; using the keyword match instead", file=sys.stderr)
        return None, {}
    if chosen is not None and chosen != name:
        return None, {}  # the person named a template: the model's pick is not used
    return name, values


def _draft(args: argparse.Namespace) -> int:
    by_model = False
    try:
        values = _parse_values(args.values)
        template = args.template
        if args.llm:
            picked, from_model = _ask_model(args.sentence, template)
            if picked is not None:
                by_model = template is None
                template = picked
                values = {**from_model, **values}
        policies = load_policies(args.policies)
        traces = load_traces(args.traces)
        result = draft(args.sentence, values, policies, traces, template)
    except (PolicyError, TraceError) as exc:
        return _fail("draft", str(exc))
    except DraftError as exc:
        return _fail("draft", str(exc), 2 if exc.usage else 1)
    line, passed = _gate_line(result)
    print(f"template: {result.template}" + (" (chosen by the model)" if by_model else ""))
    print("rule:")
    print(policy_to_yaml(result.policy).rstrip("\n"))
    print(f"cases ({len(result.cases)}), as JSON lines:")
    for case in result.cases:
        print(_case_json(case))
    print(line)
    if not passed:
        for change in result.existing.changes[:5]:
            print(f"  {change.file}:{change.line} {change.tool}: {change.before} -> {change.after}")
        print("nothing was written")
        return 1
    cases_path = Path(args.write_cases) if args.write_cases else None
    if cases_path is not None and cases_path.exists():
        return _fail("draft", f"{cases_path} already exists; nothing was written", 1)
    if args.write_rule:
        try:
            append_rule(Path(args.write_rule), result.policy)
        except WriteError as exc:
            return _fail("draft", str(exc), 1)
        print(f"wrote {result.policy.id} to {args.write_rule}")
    if cases_path is not None:
        try:
            cases_path.write_text("".join(_case_json(c) + "\n" for c in result.cases))
        except OSError as exc:
            return _fail("draft", f"cannot write {cases_path}: {exc.strerror or exc}", 1)
        print(f"wrote {len(result.cases)} cases to {cases_path}")
    return 0
