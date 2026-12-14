"""Guard a dict of tools, and run the tool calls a model returns (OpenAI or Anthropic shape).

No vendor SDK is imported: tool calls are read as dicts or as objects with the same attributes.
Every call goes through `run.guard`, so Veto checks it before it runs. A blocked or held call
becomes the tool result, in words the model can pass on to its user.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from veto_guard.client import Run
from veto_guard.errors import (
    ApprovalRequired,
    VetoBlocked,
    VetoRequestError,
    VetoUnavailable,
)

Tool = Callable[..., Any]
Message = dict[str, Any]


def protect(run: Run, tools: Mapping[str, Tool], **guard_kwargs: Any) -> dict[str, Tool]:
    """Return the same tools, each guarded under its dict key as the tool name.

    `guard_kwargs` are passed to `run.guard` (`wait_for_approval`, `on_pending`).
    """
    return {name: run.guard(tool=name, **guard_kwargs)(fn) for name, fn in tools.items()}


def run_tool_calls(
    run: Run, tool_calls: Iterable[Any], tools: Mapping[str, Tool], **guard_kwargs: Any
) -> list[Message]:
    """Run each tool call the model made, guarded, and return the messages to send back.

    OpenAI `tool_calls` give `{"role": "tool", ...}` messages; Anthropic `tool_use` blocks give
    `tool_result` blocks. Other blocks (text) are skipped. A call that cannot run (bad
    arguments, unknown tool, blocked, held, Veto unreachable, tool error) is an error result
    for that call only.
    """
    guarded = protect(run, tools, **guard_kwargs)
    out: list[Message] = []
    for call in map(_parse, tool_calls):
        if call is None:
            continue
        out.append(_finish(call, _run_sync(call, guarded, tools)))
    return out


async def arun_tool_calls(
    run: Run, tool_calls: Iterable[Any], tools: Mapping[str, Tool], **guard_kwargs: Any
) -> list[Message]:
    """`run_tool_calls` for async tools (sync tools work too). Calls run one after another."""
    guarded = protect(run, tools, **guard_kwargs)
    out: list[Message] = []
    for call in map(_parse, tool_calls):
        if call is None:
            continue
        out.append(_finish(call, await _run_async(call, guarded)))
    return out


@dataclass
class _Call:
    shape: str  # "openai" or "anthropic"
    id: str
    name: str
    args: dict[str, Any] | None
    problem: str = ""


@dataclass
class _Outcome:
    text: str
    is_error: bool


def _get(obj: Any, key: str, default: Any = None) -> Any:
    return obj.get(key, default) if isinstance(obj, Mapping) else getattr(obj, key, default)


def _parse(raw: Any) -> _Call | None:
    if _get(raw, "type") == "tool_use":
        args = _get(raw, "input", {})
        call = _Call("anthropic", str(_get(raw, "id", "")), str(_get(raw, "name", "")), args)
    elif (fn := _get(raw, "function")) is not None:
        args = _get(fn, "arguments", "")
        call = _Call("openai", str(_get(raw, "id", "")), str(_get(fn, "name", "")), None)
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except ValueError:
                args = None
    else:
        return None
    if isinstance(args, Mapping):
        call.args = dict(args)
    else:
        call.args = None
        call.problem = f"The arguments for {call.name} were not a JSON object, so it did not run."
    return call


def _unrunnable(call: _Call, tools: Mapping[str, Tool]) -> _Outcome | None:
    if call.name not in tools:
        return _Outcome(f"There is no tool named {call.name}, so nothing ran.", True)
    if call.args is None:
        return _Outcome(call.problem, True)
    return None


def _run_sync(call: _Call, guarded: Mapping[str, Tool], tools: Mapping[str, Tool]) -> _Outcome:
    if (bad := _unrunnable(call, tools)) is not None:
        return bad
    fn = guarded[call.name]
    if inspect.iscoroutinefunction(fn):
        return _Outcome(f"{call.name} is async; use arun_tool_calls. It did not run.", True)
    assert call.args is not None
    try:
        return _Outcome(_text(fn(**call.args)), False)
    except Exception as exc:
        return _failure(call, exc)


async def _run_async(call: _Call, guarded: Mapping[str, Tool]) -> _Outcome:
    if (bad := _unrunnable(call, guarded)) is not None:
        return bad
    fn = guarded[call.name]
    assert call.args is not None
    try:
        value = fn(**call.args)
        if inspect.isawaitable(value):
            value = await value
        return _Outcome(_text(value), False)
    except Exception as exc:
        return _failure(call, exc)


def _failure(call: _Call, exc: Exception) -> _Outcome:
    if isinstance(exc, VetoBlocked | ApprovalRequired):
        return _Outcome(exc.for_model(), True)
    if isinstance(exc, VetoUnavailable):
        return _Outcome(
            f"Veto could not be reached, so {call.name} did not run. Tell the user it was not "
            "done.",
            True,
        )
    if isinstance(exc, VetoRequestError):
        return _Outcome(f"Veto refused to check {call.name} ({exc}), so it did not run.", True)
    # Only the type: the message may hold data the model should not see.
    return _Outcome(f"{call.name} failed with {type(exc).__name__}.", True)


def _text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, default=str)


def _finish(call: _Call, outcome: _Outcome) -> Message:
    if call.shape == "anthropic":
        return {
            "type": "tool_result",
            "tool_use_id": call.id,
            "content": outcome.text,
            "is_error": outcome.is_error,
        }
    return {"role": "tool", "tool_call_id": call.id, "content": outcome.text}
