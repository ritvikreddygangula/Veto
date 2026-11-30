"""Draft a trace file from one demo agent run, for a human to label.

    uv run python sim/cassette_to_traces.py --veto-url http://127.0.0.1:8080 \\
        --run-id <the "veto run" id the agent printed> --out draft.jsonl

The input is the run as Veto stored it (GET /v1/runs/{run_id}), not the cassette. Every
guarded tool call reaches Veto, so the run already holds each call's tool, args, order,
decision and reported result: all a trace line needs. The cassette only adds what the
model said, and calls the agent rejected before Veto (bad JSON, unknown tools) are not
tool calls a policy could judge.

Each call becomes one line in the trace format (spec section 14): run_id, step, tool,
args, result (allowed calls that succeeded), a note with what Veto decided, and
"expect": "LABEL_ME". LABEL_ME is not a valid label, so `veto test` and load_traces
refuse the file until a human replaces every LABEL_ME with allow, block or
require_approval, judged by what should happen rather than by what Veto did. Only then
does the file go into testdata/traces.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import httpx

UNLABELED = "LABEL_ME"


def run_to_traces(run: dict[str, Any]) -> list[dict[str, Any]]:
    """One unlabeled trace line per call, in the order Veto saw them."""
    lines: list[dict[str, Any]] = []
    for step, call in enumerate(sorted(run["calls"], key=lambda c: c["seq"]), start=1):
        policies = [v["policy_id"] for v in call.get("violations") or []]
        veto_said = call["decision"] + (f" ({', '.join(policies)})" if policies else "")
        line: dict[str, Any] = {
            "run_id": run["run_id"],
            "step": step,
            "tool": call["tool"],
            "args": call["args"],
        }
        if call["decision"] == "allow" and call.get("status") == "succeeded" and call["result"]:
            line["result"] = call["result"]
        line["expect"] = UNLABELED
        line["note"] = f"draft from demo agent; Veto said {veto_said}; label what should happen"
        lines.append(line)
    return lines


def fetch_run(veto_url: str, run_id: str) -> dict[str, Any]:
    resp = httpx.get(f"{veto_url.rstrip('/')}/v1/runs/{run_id}", timeout=10.0)
    resp.raise_for_status()
    data: dict[str, Any] = resp.json()
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Draft an unlabeled trace file from a run.")
    parser.add_argument("--veto-url", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--out", type=Path, help="write here instead of stdout")
    args = parser.parse_args(argv)
    try:
        run = fetch_run(args.veto_url, args.run_id)
    except (httpx.HTTPError, ValueError) as exc:
        print(f"cassette_to_traces: cannot fetch run {args.run_id!r}: {exc}", file=sys.stderr)
        return 1
    text = "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in run_to_traces(run))
    if args.out is None:
        sys.stdout.write(text)
    else:
        args.out.write_text(text, encoding="utf-8")
        print(f"wrote {len(run['calls'])} draft line(s) to {args.out}; label every LABEL_ME")
    return 0


if __name__ == "__main__":
    sys.exit(main())
