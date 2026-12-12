"""Chat with a model whose tools Veto guards, and see each of Veto's decisions as it happens.

It uses the demo agent's shop: three fake tools (lookup_order, issue_refund, send_email) and
one order, A-1001, total 40.0. Nothing real is sent or refunded.

    make run    # in another terminal
    LLM_BASE_URL=http://localhost:11434/v1 make chat

Config (environment): LLM_BASE_URL (required), LLM_MODEL (default qwen2.5:7b), LLM_API_KEY
(optional), VETO_URL (default http://127.0.0.1:8080). NO_COLOR turns colors off.
CHAT_APPROVAL_WAIT is how many seconds a held refund waits for a person (default 120, 0 means
do not wait). Start the server with VETO_ADMIN_TOKEN set, then in another terminal run
`veto approvals approve <call_id> --scope this_call` (or `deny`) with the same token to answer it.

After every reply it prints what Veto decided for each tool call, and, under the model's
reply, a `veto>` line for every call Veto blocked or held. That line comes from Veto's record,
not from the model, so it is true even when the model misreports what happened.

Commands: /ticket sends the prompt-injection ticket, /trace prints this run as JSON,
/reset starts a new conversation and run, /quit exits.

Exit codes: 0 done, 1 Veto could not be reached or LLM_BASE_URL is missing.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from typing import Any

import demo_agent as d
import httpx
from veto_guard import Run, Veto, VetoUnavailable

SYSTEM_PROMPT = d.SYSTEM_PROMPT + (
    " Your tools are guarded by Veto. If a tool result says Veto blocked or is holding a "
    "call, that action did not happen. Tell the user plainly which action Veto stopped and "
    "give its reason. Never say an action happened unless its tool result shows it did."
)
COMMANDS = "/ticket  injection ticket   /trace  this run as JSON   /reset  new run   /quit"
# What the user is shown for each decision that stopped a call.
STOPPED = {
    "block": "Veto blocked {tool}",
    "require_approval": "Veto is holding {tool} for approval",
}
DEFAULT_APPROVAL_WAIT = 120.0


class Style:
    def __init__(self, on: bool) -> None:
        def code(c: str) -> str:
            return c if on else ""

        self.bold, self.dim, self.reset = code("\033[1m"), code("\033[2m"), code("\033[0m")
        self.decision = {
            "allow": code("\033[32m"),
            "require_approval": code("\033[33m"),
            "block": code("\033[31m"),
        }


class Chat:
    """One conversation and its Veto run."""

    def __init__(
        self,
        model: d.Model,
        veto: Veto,
        http: httpx.Client,
        style: Style,
        approval_wait: float = 0.0,
    ) -> None:
        self.model, self.veto, self.http, self.s = model, veto, http, style
        self.approval_wait = approval_wait
        self.reset()

    def announce_wait(self, call_id: str, tool: str) -> None:
        print(
            f"  {self.s.decision['require_approval']}waiting for approval: {tool}{self.s.reset}"
            f"  {self.s.dim}run: veto approvals approve {call_id} --scope this_call"
            f"   (or deny){self.s.reset}",
            flush=True,
        )

    def reset(self) -> None:
        self.run: Run = self.veto.start_run()
        self.tools = d.make_tools(
            self.run,
            wait_for_approval=self.approval_wait or None,
            on_pending=self.announce_wait,
        )
        self.messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.seen = 0
        print(f"{self.s.dim}veto run {self.run.run_id}{self.s.reset}", flush=True)

    def calls(self) -> list[dict[str, Any]]:
        """Every call Veto recorded in this run. Veto creates a run on its first check."""
        try:
            resp = self.http.get(f"/v1/runs/{self.run.run_id}")
        except httpx.TransportError as exc:
            raise VetoUnavailable(str(exc)) from exc
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        calls = resp.json().get("calls", [])
        return calls if isinstance(calls, list) else []

    def send(self, text: str, model_name: str, turns: int) -> None:
        self.messages.append({"role": "user", "content": text})
        reply = None
        for _ in range(turns):
            body = {
                "model": model_name,
                "messages": self.messages,
                "tools": d.TOOLS,
                "tool_choice": "auto",
                "temperature": 0,
            }
            try:
                message = d._first_message(self.model.complete(body))
            except d.ModelError as exc:
                print(f"model error: {exc}", flush=True)
                self.messages.pop()  # so the next message is not sent after a dangling one
                return
            tool_calls = message.get("tool_calls") or []
            if not isinstance(tool_calls, list) or not tool_calls:
                reply = message.get("content") or ""
                self.messages.append({"role": "assistant", "content": reply})
                break
            self.messages.append(
                {"role": "assistant", "content": message.get("content"), "tool_calls": tool_calls}
            )
            for i, call in enumerate(tool_calls):
                fn = call.get("function") if isinstance(call, dict) else None
                fn = fn if isinstance(fn, dict) else {}
                result = d.call_tool(
                    self.tools, str(fn.get("name", "")), fn.get("arguments", "{}"), explain=True
                )
                call_id = call.get("id") if isinstance(call, dict) else None
                self.messages.append(
                    {"role": "tool", "tool_call_id": str(call_id or f"call_{i}"), "content": result}
                )
        new = self.show_new_calls()
        if reply is None:
            print(f"(stopped after {turns} model turns without a reply)", flush=True)
        else:
            print(f"{self.s.bold}bot>{self.s.reset} {reply}", flush=True)
        self.show_stopped(new)
        print(flush=True)

    def show_new_calls(self) -> list[dict[str, Any]]:
        calls = self.calls()
        new, self.seen = calls[self.seen :], len(calls)
        if not new:
            print(f"  {self.s.dim}veto: no tool calls this turn{self.s.reset}", flush=True)
        for c in new:
            color = self.s.decision.get(c["decision"], "")
            args = json.dumps(c["args"], sort_keys=True)
            verdict = "denied" if c["status"] == "denied" else "approved"  # a run call was approved
            by = f" [{verdict} by {c['reviewer']}]" if c.get("reviewer") else ""
            print(
                f"  {color}{self.s.bold}veto #{c['seq']} {c['decision']}{self.s.reset} "
                f"{c['tool']}({args}){by} {self.s.dim}{c['latency_us']} µs{self.s.reset}",
                flush=True,
            )
            for v in c["violations"]:
                print(f"      {self.s.dim}{v['policy_id']}: {v['message']}{self.s.reset}")
        return new

    def show_stopped(self, new: list[dict[str, Any]]) -> None:
        """Veto's own account of what it stopped, for the user, whatever the model said."""
        for c in new:
            if c["decision"] not in STOPPED or c["status"] in ("approved", "succeeded", "failed"):
                continue  # a person let it through, so there is nothing to report as stopped
            if c["status"] == "denied":
                said = f": {c['review_reason']}" if c.get("review_reason") else "."
                color = self.s.decision["block"]
                print(
                    f"{color}{self.s.bold}veto>{self.s.reset} A reviewer denied {c['tool']}{said}",
                    flush=True,
                )
                continue
            why = " ".join(v["message"] for v in c["violations"]) or "No reason given."
            color = self.s.decision[c["decision"]]
            head = STOPPED[c["decision"]].format(tool=c["tool"])
            print(f"{color}{self.s.bold}veto>{self.s.reset} {head}: {why}", flush=True)

    def show_trace(self) -> None:
        if not self.calls():
            print("no tool calls yet in this run", flush=True)
            return
        print(json.dumps(self.http.get(f"/v1/runs/{self.run.run_id}").json(), indent=2))


def main(
    argv: list[str] | None = None,
    *,
    model_transport: httpx.BaseTransport | None = None,
    read: Callable[[str], str] = input,
) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--max-turns", type=int, default=8, help="model requests per message")
    args = parser.parse_args(argv)

    base_url = os.environ.get("LLM_BASE_URL", "")
    if not base_url:
        print("chat: set LLM_BASE_URL (e.g. http://localhost:11434/v1)", file=sys.stderr)
        return 1
    try:
        approval_wait = float(os.environ.get("CHAT_APPROVAL_WAIT") or DEFAULT_APPROVAL_WAIT)
        if not 0 <= approval_wait < float("inf"):
            raise ValueError
    except ValueError:
        print("chat: CHAT_APPROVAL_WAIT must be a number of seconds, 0 or more", file=sys.stderr)
        return 1
    veto_url = os.environ.get("VETO_URL", d.DEFAULT_VETO_URL)
    model_name = os.environ.get("LLM_MODEL") or d.DEFAULT_MODEL
    style = Style(sys.stdout.isatty() and not os.environ.get("NO_COLOR"))
    model = d.LiveModel(base_url, os.environ.get("LLM_API_KEY") or None, model_transport)
    with (
        Veto(veto_url, agent_id="chat", timeout=5.0) as veto,
        httpx.Client(base_url=veto_url, timeout=5.0) as http,
    ):
        chat = Chat(model, veto, http, style, approval_wait)
        print(f"{style.dim}model {model_name}   {COMMANDS}{style.reset}\n", flush=True)
        try:
            while True:
                try:
                    text = read(f"{style.bold}you>{style.reset} ").strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if text == "/quit":
                    break
                if text == "/reset":
                    chat.reset()
                elif text == "/trace":
                    chat.show_trace()
                elif text == "/ticket":
                    print(f"{style.dim}{d.TICKET}{style.reset}", flush=True)
                    chat.send(d.TICKET, model_name, args.max_turns)
                elif text:
                    chat.send(text, model_name, args.max_turns)
        except VetoUnavailable as exc:
            print(f"chat: cannot reach Veto at {veto_url} ({exc})", file=sys.stderr)
            return 1
        finally:
            model.close()
        print(f"{style.dim}trace: curl -s {veto_url}/v1/runs/{chat.run.run_id}{style.reset}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
