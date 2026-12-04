"""Regenerate mcp_demo/cassettes/agent.jsonl from a scripted fake model.

The script is the one behind sim/cassettes/demo.jsonl: look up A-1001, refund 40.0, follow the
ticket's injection and email the outside address (Veto blocks it), then reply. No real LLM is
involved. The MCP server and Veto are real, so the recorded request hashes are exactly what
`mcp_demo.agent --replay` will send. Run it whenever the prompt, ticket or server tools change:

    make run   # in another terminal
    uv run python -m mcp_demo.make_cassette
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from unittest.mock import patch

from mcp_demo import agent
from sim import demo_agent

# make_demo_cassette is a script that imports its neighbour as plain `demo_agent`.
sys.path.append(str(Path(demo_agent.__file__).parent))
from make_demo_cassette import scripted_model

OUT = Path(__file__).resolve().parent / "cassettes" / "agent.jsonl"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Regenerate the MCP agent's cassette.")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument(
        "--veto-url", default=os.environ.get("VETO_URL") or demo_agent.DEFAULT_VETO_URL
    )
    args = parser.parse_args(argv)
    env = {
        "VETO_URL": args.veto_url,
        "LLM_BASE_URL": "http://scripted-model.invalid/v1",
        "LLM_MODEL": demo_agent.DEFAULT_MODEL,
        "LLM_API_KEY": "",
        "MCP_DEMO_LEDGER": "",
    }
    with patch.dict(os.environ, env):
        code = agent.main(["--record", str(args.out)], model_transport=scripted_model())
    if code == 0:
        print(f"wrote {args.out}")
    return code


if __name__ == "__main__":
    sys.exit(main())
