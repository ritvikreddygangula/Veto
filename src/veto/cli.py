"""Command line entry point: veto serve | validate | test."""

from __future__ import annotations

import argparse
import asyncio
import importlib.resources
import ipaddress
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, Literal

import httpx
import uvicorn

from veto import (
    approvals_cli,
    auto_cli,
    feedback_cli,
    init_cli,
    policies_cli,
    shadow_cli,
    suggestions_cli,
)
from veto.api.app import create_app
from veto.api.notify import WebhookNotifier, parse_http_url
from veto.assist import cli as assist_cli
from veto.assist.suggest import suggest
from veto.config import parse_duration_ms
from veto.dotenv import load_dotenv
from veto.engine import Engine
from veto.feedback import parse_redact_paths
from veto.logging import configure_logging
from veto.policy import PolicyError, load_policies
from veto.replay.feedback_cases import counterexamples as counterexamples_for
from veto.replay.feedback_cases import feedback_cases
from veto.replay.metrics import Summary, summarize
from veto.replay.report import render_json, render_text
from veto.replay.runner import replay_sync
from veto.replay.traces import TraceError, load_traces
from veto.state.base import Store
from veto.state.memory import MemoryStore

log = logging.getLogger("veto")

DEFAULT_ADDR = "127.0.0.1:8080"
DEFAULT_POLICIES = "./policies"
DEFAULT_TRACES = "./testdata/traces"
DEFAULT_STORE = "memory"
STORES = ("memory", "postgres")
DEFAULT_SLOW_EVAL_WARN = "50ms"


def parse_addr(addr: str) -> tuple[str, int]:
    """Split "host:port" into (host, port). Raise ValueError naming the bad addr."""
    host, sep, port_text = addr.rpartition(":")
    if not sep or not host or not port_text.isdigit() or not 0 < int(port_text) < 65536:
        raise ValueError(f"addr must look like host:port, got {addr!r}")
    return host, int(port_text)


def is_loopback(host: str) -> bool:
    """True if host only accepts connections from this machine."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _threshold(text: str) -> float:
    """Parse a --min-* value: a number from 0.0 to 1.0. NaN and inf are rejected."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not 0.0 <= value <= 1.0:
        raise argparse.ArgumentTypeError(f"must be between 0.0 and 1.0, got {text!r}")
    return value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="veto", description="Policy checks for agent tool calls.")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the HTTP API")
    serve.add_argument("--addr", default=os.environ.get("VETO_ADDR") or DEFAULT_ADDR)
    serve.add_argument("--policies", default=os.environ.get("VETO_POLICIES") or None)
    serve.add_argument("--store", default=os.environ.get("VETO_STORE") or DEFAULT_STORE)
    serve.add_argument(
        "--database-url",
        default=os.environ.get("VETO_DATABASE_URL") or None,
        help="postgresql://user:password@host:port/db, required with --store postgres",
    )
    serve.add_argument(
        "--slow-eval-warn",
        default=os.environ.get("VETO_SLOW_EVAL_WARN") or DEFAULT_SLOW_EVAL_WARN,
    )

    validate = sub.add_parser("validate", help="validate policy files")
    validate.add_argument("--policies", default=os.environ.get("VETO_POLICIES") or DEFAULT_POLICIES)
    test = sub.add_parser("test", help="replay labeled traces against policies")
    test.add_argument("--policies", default=os.environ.get("VETO_POLICIES") or DEFAULT_POLICIES)
    test.add_argument("--traces", default=DEFAULT_TRACES, help="a .jsonl file or a directory")
    test.add_argument("--json", action="store_true", help="print one JSON object")
    test.add_argument("--min-precision", type=_threshold, default=0.0)
    test.add_argument("--min-recall", type=_threshold, default=0.0)
    test.add_argument(
        "--suggest", action="store_true", help="propose a fix for each group of wrong answers"
    )
    test.add_argument(
        "--feedback",
        action="store_true",
        help="also replay stored admin decisions as labeled cases (needs VETO_ADMIN_TOKEN)",
    )
    test.add_argument(
        "--counterexamples",
        action="store_true",
        help="also replay boundary cases around approved decisions (needs --feedback, --baseline)",
    )
    test.add_argument(
        "--baseline",
        default=None,
        help="the rules in force today: they label the counterexamples",
    )
    test.add_argument(
        "--url",
        default=os.environ.get("VETO_URL") or approvals_cli.DEFAULT_URL,
        help="the Veto server --feedback reads from (env VETO_URL)",
    )
    approvals_cli.add_parser(sub)
    assist_cli.add_parser(sub)
    feedback_cli.add_parser(sub)
    policies_cli.add_parser(sub)
    shadow_cli.add_parser(sub)
    init_cli.add_parser(sub)
    suggestions_cli.add_parser(sub)
    auto_cli.add_parser(sub)
    return parser


async def _preflight(database_url: str) -> None:
    """Connect once and migrate, so a bad URL fails here with one clear line, not a traceback."""
    import psycopg

    from veto.state.migrate import migrate

    async with await psycopg.AsyncConnection.connect(database_url, connect_timeout=5) as conn:
        await migrate(conn)


def _redact(message: str, database_url: str) -> str:
    """Remove the URL's password from a message, in case a driver ever echoes it."""
    from psycopg.conninfo import conninfo_to_dict

    try:
        password = conninfo_to_dict(database_url).get("password")
    except Exception:
        return message
    return message.replace(str(password), "***") if password else message


def _poll_seconds(text: str | None, name: str = "VETO_POLICY_POLL", default: float = 3.0) -> float:
    """An interval from the environment as seconds: 3s, 500ms, or 0 to turn it off."""
    if not text:
        return default
    try:
        return 0.0 if text == "0" else parse_duration_ms(text) / 1000
    except ValueError:
        raise ValueError(f"{name} must look like 3s, 500ms or 0") from None


def _whole_number(name: str, raw: str | None, default: int) -> int:
    """A whole number of 0 or more from the environment; unset or empty means the default."""
    if raw is None or raw == "":
        return default
    if not raw.isascii() or not raw.isdigit():
        raise ValueError(f"{name} must be a whole number of 0 or more")
    return int(raw)


def bundled_policies() -> Path:
    """The starter rules that ship inside the package."""
    return Path(str(importlib.resources.files("veto") / "starter"))


def resolve_policies(arg: str | None, cwd: Path) -> Path:
    """The rules folder: an explicit one, else ./policies, else the bundled starter rules."""
    if arg:
        return Path(arg)
    local = cwd / DEFAULT_POLICIES
    return local if local.is_dir() else bundled_policies()


def _mode(raw: str | None) -> Literal["enforce", "observe"]:
    """VETO_MODE: enforce (default) acts on decisions, observe records them and blocks nothing."""
    if not raw:
        return "enforce"
    if raw == "enforce":
        return "enforce"
    if raw == "observe":
        return "observe"
    raise ValueError(f'VETO_MODE must be "enforce" or "observe", got {raw!r}')


def _serve(
    addr: str, policies: str | None, store_kind: str, database_url: str | None, slow_eval_warn: str
) -> int:
    try:
        host, port = parse_addr(addr)
        slow_ms = parse_duration_ms(slow_eval_warn)
    except ValueError as exc:
        print(f"veto: {exc}", file=sys.stderr)
        return 2
    webhook = os.environ.get("VETO_APPROVAL_WEBHOOK") or None
    public_url = os.environ.get("VETO_PUBLIC_URL") or None
    try:
        try:
            feedback_redact = parse_redact_paths(os.environ.get("VETO_FEEDBACK_REDACT"))
        except ValueError as exc:
            raise ValueError(f"VETO_FEEDBACK_REDACT: {exc}") from None
        poll_seconds = _poll_seconds(os.environ.get("VETO_POLICY_POLL"))
        auto_poll = _poll_seconds(os.environ.get("VETO_AUTO_POLL"), "VETO_AUTO_POLL", 30.0)
        suggest_min_shadow = _whole_number(
            "VETO_SUGGEST_MIN_SHADOW", os.environ.get("VETO_SUGGEST_MIN_SHADOW"), 20
        )
        mode = _mode(os.environ.get("VETO_MODE"))
        if webhook:
            parse_http_url(webhook, "VETO_APPROVAL_WEBHOOK")
        if public_url:
            parse_http_url(public_url, "VETO_PUBLIC_URL")
    except ValueError as exc:
        print(f"veto serve: {exc}", file=sys.stderr)
        return 2
    if store_kind not in STORES:
        print(
            f'veto serve: store must be "memory" or "postgres", got "{store_kind}"', file=sys.stderr
        )
        return 2
    if store_kind == "postgres" and not database_url:
        print(
            "veto serve: --store postgres needs --database-url (or VETO_DATABASE_URL)",
            file=sys.stderr,
        )
        return 2
    admin_token = os.environ.get("VETO_ADMIN_TOKEN") or None
    context_token = os.environ.get("VETO_CONTEXT_TOKEN") or None
    if context_token is not None and context_token == admin_token:
        print(
            "veto serve: VETO_CONTEXT_TOKEN and VETO_ADMIN_TOKEN must differ"
            " (the agent-facing backend must not hold the admin token)",
            file=sys.stderr,
        )
        return 2
    configure_logging()
    if admin_token is None:
        log.warning("VETO_ADMIN_TOKEN is not set: approving or denying held calls is disabled")
    try:
        chosen = resolve_policies(policies, Path.cwd())
        log.info("rules: %s", chosen)
        engine = Engine.from_policy_set(load_policies(chosen), slow_eval_warn_ms=slow_ms)
    except PolicyError as exc:
        print(f"veto serve: {exc}", file=sys.stderr)
        return 2
    store: Store = MemoryStore()
    if store_kind == "postgres":
        assert database_url is not None
        import psycopg

        from veto.state.postgres import PostgresStore

        try:
            asyncio.run(_preflight(database_url))
        except psycopg.ProgrammingError:
            # An unparsable URL is echoed whole in psycopg's message, password included.
            print(
                "veto serve: --database-url is not a valid connection string;"
                " expected postgresql://user:password@host:port/db",
                file=sys.stderr,
            )
            return 2
        except psycopg.Error as exc:
            message = _redact(str(exc).strip(), database_url)
            print(f"veto serve: cannot connect to database: {message}", file=sys.stderr)
            return 1
        store = PostgresStore(database_url)
    if not is_loopback(host):
        log.warning(
            "binding %s: the Veto API is unauthenticated and reachable from other machines",
            host,
        )
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(
                engine,
                store,
                admin_token=admin_token,
                context_token=context_token,
                feedback_redact=feedback_redact,
                policy_poll_seconds=poll_seconds,
                suggest_min_shadow=suggest_min_shadow,
                auto_poll_seconds=auto_poll,
                mode=mode,
                notifier=WebhookNotifier(webhook, public_url=public_url) if webhook else None,
            ),
            host=host,
            port=port,
            log_config=None,
            access_log=False,
        )
    )
    try:
        server.run()
    except SystemExit as exc:
        # uvicorn exits with its own status (3 on a bind failure) after logging why.
        # Spec section 13 defines only 0, 1 and 2, so any failure becomes 1.
        return 0 if exc.code in (0, None) else 1
    return 0 if server.started else 1


def _validate(policies: str) -> int:
    """Load and compile every policy. Print a one-line summary, or the first error."""
    try:
        engine = Engine.from_policy_set(load_policies(policies))
    except PolicyError as exc:
        print(f"veto validate: {exc}", file=sys.stderr)
        return 2
    print(f"ok: {len(engine.policies)} policies, {engine.policy_version}")
    return 0


def _threshold_failures(summary: Summary, min_precision: float, min_recall: float) -> list[str]:
    """Name each metric below its threshold. A null metric fails any threshold above 0.0."""
    failures = []
    for name, value, minimum in (
        ("precision", summary.precision, min_precision),
        ("recall", summary.recall, min_recall),
    ):
        if value is None and minimum > 0.0:
            failures.append(f"{name} is null (no data), below --min-{name} {minimum}")
        elif value is not None and value < minimum:
            failures.append(f"{name} {value:.3f} is below --min-{name} {minimum}")
    return failures


def _fetch_feedback(url: str) -> list[dict[str, Any]] | int:
    """Stored admin decisions from the server, or the exit code after printing why not."""
    token = os.environ.get("VETO_ADMIN_TOKEN")
    if not token:
        print(
            "veto test: --feedback needs VETO_ADMIN_TOKEN (the server's admin token)",
            file=sys.stderr,
        )
        return 2
    try:
        with httpx.Client(
            base_url=url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=15.0,
            transport=approvals_cli._transport,
        ) as c:
            data = approvals_cli._json(c.get("/v1/feedback", params={"limit": 500}), "veto test")
    except httpx.TransportError as exc:
        print(f"veto test: cannot reach {url} ({type(exc).__name__})", file=sys.stderr)
        return 1
    if data is None:
        return 1
    rows = data.get("feedback")
    if not isinstance(rows, list):
        print("veto test: unexpected answer from the server", file=sys.stderr)
        return 1
    return [r for r in rows if isinstance(r, dict)]


def _test(
    policies: str,
    traces: str,
    as_json: bool,
    min_precision: float,
    min_recall: float,
    suggest_fixes: bool = False,
    *,
    feedback_url: str | None = None,
    counterexample_baseline: str | None = None,
    counterexamples: bool = False,
) -> int:
    """Replay labeled traces. Exit 1 on a mismatch or missed threshold, 2 on a load error."""
    if counterexamples and feedback_url is None:
        print("veto test: --counterexamples needs --feedback", file=sys.stderr)
        return 2
    if counterexamples and counterexample_baseline is None:
        print(
            "veto test: --counterexamples needs --baseline DIR (the rules in force)",
            file=sys.stderr,
        )
        return 2
    try:
        policy_set = load_policies(policies)
        engine = Engine.from_policy_set(policy_set)
        lines = load_traces(traces)
        baseline = (
            Engine.from_policy_set(load_policies(counterexample_baseline))
            if counterexamples and counterexample_baseline
            else None
        )
    except (PolicyError, TraceError) as exc:
        print(f"veto test: {exc}", file=sys.stderr)
        return 2
    if feedback_url is not None:
        rows = _fetch_feedback(feedback_url)
        if isinstance(rows, int):
            return rows
        lines = [*lines, *feedback_cases(rows)]
        if baseline is not None:
            lines = [*lines, *counterexamples_for(rows, baseline)]
    outcomes = replay_sync(engine, lines)
    summary = summarize(outcomes)
    render = render_json if as_json else render_text
    report = render(outcomes, summary).rstrip("\n")
    if suggest_fixes:
        results = suggest(policy_set, lines)
        if as_json:
            payload = json.loads(report)
            payload["suggestions"] = assist_cli.suggestions_json(results)
            report = json.dumps(payload, indent=2, allow_nan=False)
        else:
            report += "\n\n" + assist_cli.render_suggestions(results)
    print(report)
    failures = _threshold_failures(summary, min_precision, min_recall)
    for failure in failures:
        print(f"veto test: {failure}", file=sys.stderr)
    return 1 if summary.mismatches or failures else 0


def main(argv: list[str] | None = None) -> int:
    words = sys.argv[1:] if argv is None else argv
    if not words or words[0] != "init":
        load_dotenv(
            Path.cwd() / ".env"
        )  # before the parser reads its defaults from the environment
    args = _build_parser().parse_args(argv)
    if args.command == "init":
        return init_cli.run_init(args)
    if args.command == "serve":
        return _serve(args.addr, args.policies, args.store, args.database_url, args.slow_eval_warn)
    if args.command == "policies":
        return policies_cli.run_policies(args)
    if args.command == "shadow":
        return shadow_cli.run_shadow(args)
    if args.command == "suggestions":
        return suggestions_cli.run_suggestions(args)
    if args.command == "auto":
        return auto_cli.run_auto(args)
    if args.command == "feedback":
        return feedback_cli.run_feedback(args)
    if args.command == "rules":
        return assist_cli.run_rules(args)
    if args.command == "approvals":
        return approvals_cli.run_approvals(args)
    if args.command == "validate":
        return _validate(args.policies)
    return _test(
        args.policies,
        args.traces,
        args.json,
        args.min_precision,
        args.min_recall,
        args.suggest,
        feedback_url=args.url if args.feedback else None,
        counterexample_baseline=args.baseline,
        counterexamples=args.counterexamples,
    )


if __name__ == "__main__":
    sys.exit(main())
