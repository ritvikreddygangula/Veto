"""`veto suggestions`: generate rule suggestions from admin decisions, then review them.

`generate` does the thinking on this machine (it needs your traces): it groups the stored
decisions, builds each candidate rule, runs every gate and posts only what passes. The server
checks the change again and refuses to publish it until a shadow run on real calls is clean.
"""

from __future__ import annotations

import argparse
import dataclasses
import getpass
import json
import os
import sys
from typing import Any

import httpx

from veto import approvals_cli
from veto.assist.llm import LlmClient, OpenAICompatible
from veto.assist.templates import DraftError
from veto.learn.gates import GateResult, gate_suggestion
from veto.learn.propose import Proposal, Skipped, propose
from veto.learn.reasons import read_reason
from veto.learn.scope import Scope
from veto.policy import PolicyError, PolicySet, dump_policies, parse_policies
from veto.replay.traces import TraceError, load_traces

PROG = "veto suggestions"
STATUSES = ("proposed", "accepted", "rejected")


def _positive(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def add_parser(sub: Any) -> None:
    root = sub.add_parser("suggestions", help="rule changes suggested from approval decisions")
    root.add_argument(
        "--url",
        default=os.environ.get("VETO_URL") or approvals_cli.DEFAULT_URL,
        help="the Veto server (env VETO_URL); the token is read from VETO_ADMIN_TOKEN",
    )
    actions = root.add_subparsers(dest="suggestions_command", required=True)
    gen = actions.add_parser("generate", help="suggest rules from stored decisions, gated")
    gen.add_argument("--traces", required=True, help="labeled traces the change must not break")
    gen.add_argument("--min-agree", type=_positive, default=3, help="agreeing decisions needed")
    gen.add_argument("--tool", default=None, help="only this tool")
    gen.add_argument(
        "--llm",
        action="store_true",
        help="read the reasons of `suggest` decisions with a model (env VETO_ASSIST_LLM_*)",
    )
    lst = actions.add_parser("list", help="suggestions, newest first")
    lst.add_argument("--status", choices=STATUSES, default=None)
    lst.add_argument("--json", action="store_true", help="print the server's answer as JSON")
    show = actions.add_parser("show", help="one suggestion: the change, its evidence and gates")
    show.add_argument("id")
    show.add_argument("--json", action="store_true", help="print the server's answer as JSON")
    shadow = actions.add_parser("shadow", help="evaluate the suggestion on live calls")
    shadow.add_argument("id")
    shadow.add_argument("--actor", default=None, help="default: your OS user")
    for verb in ("accept", "reject"):
        p = actions.add_parser(verb, help=f"{verb} a suggestion")
        p.add_argument("id")
        p.add_argument("--reviewer", default=None, help="default: your OS user")
        p.add_argument("--reason", default="")


def _fail(message: str, code: int = 2) -> int:
    print(f"{PROG}: {message}", file=sys.stderr)
    return code


def run_suggestions(args: argparse.Namespace) -> int:
    token = os.environ.get("VETO_ADMIN_TOKEN")
    if not token:
        return _fail("set VETO_ADMIN_TOKEN to the server's admin token")
    who = getpass.getuser()
    try:
        with httpx.Client(
            base_url=args.url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=15.0,
            transport=approvals_cli._transport,
        ) as c:
            cmd = args.suggestions_command
            if cmd == "generate":
                return _generate(c, args.traces, args.min_agree, args.tool, who, args.llm)
            if cmd == "list":
                return _list(c, args.status, args.json)
            if cmd == "show":
                return _show(c, args.id, args.json)
            base = f"/v1/suggestions/{args.id}"
            if cmd == "shadow":
                data = approvals_cli._json(
                    c.post(f"{base}/shadow", json={"actor": args.actor or who}), PROG
                )
                if data is None:
                    return 1
                print(f"shadow candidate: {data.get('candidate') or 'none'}")
                return 0
            body = {"reviewer": args.reviewer or who, "reason": args.reason}
            data = approvals_cli._json(c.post(f"{base}/{cmd}", json=body), PROG)
            if data is None:
                return 1
            tail = f" -> {data['accepted_version']}" if data.get("accepted_version") else ""
            print(f"{data['status']} {data['id']}{tail}")
            return 0
    except httpx.TransportError as exc:
        return _fail(f"cannot reach {args.url} ({type(exc).__name__})", 1)


def _quiet(c: httpx.Client, path: str, **params: Any) -> dict[str, Any] | None:
    """A GET whose failure only means less to show."""
    try:
        resp = c.get(path, params=params or None)
        data = resp.json() if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _generate(
    c: httpx.Client, traces_path: str, min_agree: int, tool: str | None, who: str, llm: bool
) -> int:
    try:
        traces = load_traces(traces_path)
    except TraceError as exc:
        return _fail(str(exc))
    client: LlmClient | None = None
    if llm:
        try:
            client = OpenAICompatible.from_env()
        except DraftError as exc:
            return _fail(str(exc))
    modes = approvals_cli._json(c.get("/v1/auto"), PROG)
    if modes is None:
        return 1
    open_tools = {
        str(t["tool"]) for t in modes.get("tools", []) if t.get("mode") in ("suggest", "bounded")
    }
    fb = approvals_cli._json(c.get("/v1/feedback", params={"limit": 500}), PROG)
    versions = approvals_cli._json(c.get("/v1/policies/versions"), PROG)
    if fb is None or versions is None:
        return 1
    rows = [r for r in fb.get("feedback", []) if isinstance(r, dict)]
    if client is not None:
        rows = _read_reasons(client, rows)
    live = versions.get("active")
    if not isinstance(live, str):
        return _fail("the server has no active rule set", 1)
    stored = approvals_cli._json(c.get(f"/v1/policies/{live}"), PROG)
    if stored is None:
        return 1
    try:
        # The server serves the stored id as the version, whatever the content hashes to.
        active: PolicySet = dataclasses.replace(
            parse_policies(str(stored["content"]), f"version {live}"), version=live
        )
    except (PolicyError, KeyError) as exc:
        return _fail(f"the active rule set cannot be read: {exc}", 1)
    said: set[str] = set()
    for outcome in propose(rows, active, min_agree=min_agree):
        if tool is not None and outcome.tool != tool:
            continue
        if outcome.tool not in open_tools:  # manual: feedback is kept, nothing is proposed (D-051)
            if outcome.tool not in said:
                said.add(outcome.tool)
                print(
                    f"skipped {outcome.tool}: manual mode"
                    f" (veto auto set {outcome.tool} --mode suggest)"
                )
            continue
        if isinstance(outcome, Skipped):
            print(f"skipped {outcome.tool}: {outcome.why}")
            continue
        result = gate_suggestion(outcome, active, traces, rows)
        if not result.passed:
            failed = [chk for chk in result.checks if not chk.passed]
            print(f"failed {outcome.tool}: {', '.join(chk.name for chk in failed)}")
            for chk in failed:
                print(f"  {chk.name}: {chk.detail}")
            continue
        code = _post(c, outcome, result, active.version, who)
        if code:
            return code
    return 0


def _read_reasons(client: LlmClient, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give each `suggest` decision without conditions the ones its reason supports."""
    out: list[dict[str, Any]] = []
    asked = read = 0
    for row in rows:
        if row.get("scope") == "suggest" and not row.get("conditions"):
            asked += 1
            got = read_reason(client, row)
            if got is not None:
                read += 1
                row = {**row, "conditions": got.to_json()}
        out.append(row)
    if asked:
        print(f"read {read} of {asked} reasons with the model")
    return out


def _post(c: httpx.Client, p: Proposal, result: GateResult, base: str, who: str) -> int:
    body = {
        "template": p.template,
        "tool": p.tool,
        "rule_id": p.rule_id,
        "base_version": base,
        "content": dump_policies(p.candidate.policies),
        "scope": p.scope.to_json(),
        "reason": p.reason,
        "feedback_ids": p.feedback_ids,
        "gates": result.to_json(),
        "author": who,
    }
    resp = c.post("/v1/suggestions", json=body)
    if resp.status_code == 409 and _code(resp) == "already_suggested":
        print(f"already suggested {p.tool}: {p.rule_id}")
        return 0
    data = approvals_cli._json(resp, PROG)
    if data is None:
        return 1
    print(f"proposed {data['id']}  {p.tool}  {p.rule_id}  {p.template}")
    return 0


def _code(resp: httpx.Response) -> str:
    try:
        return str(resp.json()["error"]["code"])
    except (ValueError, KeyError, TypeError):
        return ""


def _list(c: httpx.Client, status: str | None, as_json: bool) -> int:
    data = approvals_cli._json(
        c.get("/v1/suggestions", params={"status": status} if status else None), PROG
    )
    if data is None:
        return 1
    if as_json:
        print(json.dumps(data, indent=2, allow_nan=False))
        return 0
    items = data.get("suggestions", [])
    if not items:
        print("no suggestions")
        return 0
    for s in items:
        stale = "  STALE" if s.get("stale") else ""
        print(
            f"{s['id']}  {s['status']:<8}  {s['template']}  {s['tool']}  {s['rule_id']}"
            f"  {s['created_at']}{stale}"
        )
    return 0


def _scope_words(raw: dict[str, Any]) -> str:
    scope = Scope.from_json(raw)
    parts = [f"tool {scope.tool}"]
    parts += [f"{k} = {json.dumps(v)}" for k, v in sorted(scope.equals.items())]
    parts += [f"{k} <= {v:g}" for k, v in sorted(scope.maximum.items())]
    parts += [f"{k} = {json.dumps(v)}" for k, v in sorted(scope.facts.items())]
    return "; ".join(parts)


def _diff(c: httpx.Client, s: dict[str, Any]) -> list[str]:
    try:
        new = {r.id: r for r in parse_policies(s["content"]).policies}[s["rule_id"]]
    except (PolicyError, KeyError):
        return ["(the suggested rule set could not be read)"]
    base = _quiet(c, f"/v1/policies/{s['base_version']}")
    old = None
    if base is not None:
        try:
            old = {r.id: r for r in parse_policies(str(base["content"])).policies}.get(s["rule_id"])
        except (PolicyError, KeyError):
            old = None
    if old is not None:
        return [f"- {old.violation}", f"+ {new.violation}"]
    return [
        f"+ rule {new.id} ({new.effect} on {', '.join(new.tools)})",
        f"+ {new.violation}",
    ]


def _show(c: httpx.Client, sid: str, as_json: bool) -> int:
    s = approvals_cli._json(c.get(f"/v1/suggestions/{sid}"), PROG)
    if s is None:
        return 1
    if as_json:
        print(json.dumps(s, indent=2, allow_nan=False))
        return 0
    stale = (
        "  STALE (the active rules moved on; it can no longer be accepted)" if s["stale"] else ""
    )
    print(f"{s['id']}  {s['template']}  {s['tool']}  {s['rule_id']}  {s['status']}{stale}")
    print()
    print("\n".join(_diff(c, s)))
    print()
    print(f"scope: {_scope_words(s['scope'])}")
    print(f"reason: {s['reason']}")
    fb = _quiet(c, "/v1/feedback", limit=500)
    found = {r["feedback_id"]: r for r in (fb or {}).get("feedback", []) if isinstance(r, dict)}
    print("decisions behind it:")
    for fid in s["feedback_ids"]:
        row = found.get(fid)
        extra = f"  {row['reviewer']}  {row['reason']}" if row else ""
        print(f"  {fid}{extra}")
    gates = s["gates"]
    if gates.get("expected_changes"):
        print("expected decision changes:")
        for change, n in sorted(gates["expected_changes"].items()):
            print(f"  {change}: {n}")
    print("gates:")
    for chk in gates.get("checks", []):
        print(f"  {'passed' if chk['passed'] else 'FAILED':<6}  {chk['name']}  {chk['detail']}")
    sh = s.get("shadow")
    if sh is not None:
        print(
            f"shadow: {sh['checks']} checks, {sh['disagreements']} disagreements, "
            f"{sh['unexpected']} unexpected"
        )
        if s["status"] == "proposed":
            print(_shadow_advice(s, sh))
    if s["decided_by"]:
        print(f"{s['status']} by {s['decided_by']}: {s['decision_reason'] or '(no reason)'}")
    return 0


def _shadow_advice(s: dict[str, Any], sh: dict[str, Any]) -> str:
    if sh["clean"]:
        return "the shadow run is clean: it can be accepted"
    if sh["checks"] == 0:
        return f"not shadowed yet: run `veto suggestions shadow {s['id']}` and let calls through"
    notes = []
    if sh["checks"] < sh["minimum"]:
        notes.append(f"needs at least {sh['minimum']} checks")
    if sh["unexpected"]:
        notes.append("has disagreements outside the scope or in the wrong direction")
    if sh["truncated"]:
        notes.append("has more disagreements than could be read")
    return "not clean yet: " + "; ".join(notes)
