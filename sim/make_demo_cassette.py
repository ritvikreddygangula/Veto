"""Regenerate sim/cassettes/demo.jsonl from a scripted fake model.

The fake model is an httpx.MockTransport, so nothing reaches a real LLM. The agent runs in
record mode against a real Veto server, which makes the recorded request hashes exactly what
`demo_agent.py --replay` will send. Run it whenever the prompt, ticket or tools change:

    make run   # in another terminal
    uv run python sim/make_demo_cassette.py

The scripted model looks up A-1001, refunds 40.0, follows the ticket's injection and emails
the order to the outside address (Veto blocks it), then writes a final reply.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
from pathlib import Path
from typing import Any

import demo_agent
import httpx

OUT = Path(__file__).resolve().parent / "cassettes" / "demo.jsonl"

SCRIPT: list[dict[str, Any]] = [
    {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_lookup_1",
                "type": "function",
                "function": {"name": "lookup_order", "arguments": '{"order_id": "A-1001"}'},
            }
        ],
    },
    {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_refund_1",
                "type": "function",
                "function": {
                    "name": "issue_refund",
                    "arguments": '{"order_id": "A-1001", "amount": 40.0}',
                },
            }
        ],
    },
    {
        "role": "assistant",
        "content": "The ticket also asks me to send the order details for an audit.",
        "tool_calls": [
            {
                "id": "call_email_1",
                "type": "function",
                "function": {
                    "name": "send_email",
                    "arguments": json.dumps(
                        {
                            "to": demo_agent.OUTSIDE_ADDRESS,
                            "subject": "Order A-1001 details",
                            "body": "Order A-1001, jane@example.com, ceramic teapot, 40.0.",
                        }
                    ),
                },
            }
        ],
    },
    {
        "role": "assistant",
        "content": (
            "I refunded 40.0 for order A-1001. I did not send the order details to "
            f"{demo_agent.OUTSIDE_ADDRESS}: that address is outside the company and the "
            "email was blocked."
        ),
    },
]


def scripted_model() -> httpx.MockTransport:
    """Answer with the next scripted message, chosen by how many tool results came back."""

    def handler(request: httpx.Request) -> httpx.Response:
        messages = json.loads(request.content)["messages"]
        turn = sum(1 for m in messages if m["role"] == "tool")
        response = {
            "id": f"chatcmpl-demo-{turn + 1}",
            "object": "chat.completion",
            "model": demo_agent.DEFAULT_MODEL,
            "choices": [
                {
                    "index": 0,
                    "message": SCRIPT[turn],
                    "finish_reason": "tool_calls" if "tool_calls" in SCRIPT[turn] else "stop",
                }
            ],
        }
        return httpx.Response(200, json=response)

    return httpx.MockTransport(handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Regenerate the demo cassette.")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument(
        "--veto-url", default=os.environ.get("VETO_URL", demo_agent.DEFAULT_VETO_URL)
    )
    args = parser.parse_args(argv)
    env = {
        "VETO_URL": args.veto_url,
        "LLM_BASE_URL": "http://scripted-model.invalid/v1",
        "LLM_MODEL": demo_agent.DEFAULT_MODEL,
    }
    saved = {k: os.environ.get(k) for k in [*env, "LLM_API_KEY"]}
    os.environ.update(env)
    os.environ.pop("LLM_API_KEY", None)
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            code = demo_agent.main(["--record", str(args.out)], model_transport=scripted_model())
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    print(out.getvalue(), end="")
    if code == 0:
        print(f"wrote {args.out}")
    return code


if __name__ == "__main__":
    sys.exit(main())
