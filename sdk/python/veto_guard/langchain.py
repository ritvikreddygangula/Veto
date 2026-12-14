"""Guard LangChain and LangGraph tools. Needs `pip install veto-guard[langchain]`.

    from veto_guard.langchain import protect_tools
    tools = protect_tools(run, [lookup_order, issue_refund])   # use these in the agent

LangGraph's ToolNode and prebuilt agents take the same tools, so this covers LangGraph too.
By default a blocked or held call comes back as the tool's result, in words the model can pass
on, and the agent carries on. Pass `raise_on_block=True` to get VetoBlocked / ApprovalRequired
raised instead.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from veto_guard.client import Run
from veto_guard.errors import ApprovalRequired, VetoBlocked


def protect_tools(
    run: Run,
    tools: Sequence[Any],
    *,
    raise_on_block: bool = False,
    wait_for_approval: float | None = None,
) -> list[Any]:
    """Return guarded copies of LangChain tools (same name, description and schema)."""
    try:
        from langchain_core.tools import StructuredTool, ToolException
    except ImportError as exc:
        raise ImportError(
            "veto_guard.langchain needs langchain-core: pip install 'veto-guard[langchain]'"
        ) from exc

    def wrap(tool: Any) -> Any:
        name: str = tool.name
        guard = run.guard(tool=name, wait_for_approval=wait_for_approval)

        def call(**kwargs: Any) -> Any:
            return tool.invoke(kwargs)

        async def acall(**kwargs: Any) -> Any:
            return await tool.ainvoke(kwargs)

        sync, asynchronous = guard(call), guard(acall)

        def run_sync(**kwargs: Any) -> Any:
            try:
                return sync(**kwargs)
            except (VetoBlocked, ApprovalRequired) as exc:
                if raise_on_block:
                    raise
                raise ToolException(exc.for_model()) from exc

        async def run_async(**kwargs: Any) -> Any:
            try:
                return await asynchronous(**kwargs)
            except (VetoBlocked, ApprovalRequired) as exc:
                if raise_on_block:
                    raise
                raise ToolException(exc.for_model()) from exc

        return StructuredTool(
            name=name,
            description=tool.description,
            args_schema=tool.args_schema,
            func=run_sync,
            coroutine=run_async,
            handle_tool_error=True,
            return_direct=tool.return_direct,
        )

    return [wrap(t) for t in tools]
