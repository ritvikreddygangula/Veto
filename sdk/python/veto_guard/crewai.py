"""Guard CrewAI tools. Needs `pip install veto-guard[crewai]`.

    from veto_guard.crewai import protect_tools
    agent = Agent(..., tools=protect_tools(run, [lookup_order, issue_refund]))

By default a blocked or held call comes back as the tool's result, in words the model can pass
on, and the agent carries on. Pass `raise_on_block=True` to get VetoBlocked / ApprovalRequired
raised instead. Checked against CrewAI's documented tool contract (`name`, `description`,
`args_schema`, `run`), not against every CrewAI release.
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
    """Return guarded CrewAI tools with the same name, description and args_schema."""
    try:
        from crewai.tools import BaseTool  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ImportError(
            "veto_guard.crewai needs crewai: pip install 'veto-guard[crewai]'"
        ) from exc

    def wrap(tool: Any) -> Any:
        name: str = tool.name
        guarded = run.guard(tool=name, wait_for_approval=wait_for_approval)(
            lambda **kwargs: tool.run(**kwargs)
        )
        schema, description = tool.args_schema, tool.description

        class GuardedTool(BaseTool):  # type: ignore[misc]
            def _run(self, **kwargs: Any) -> Any:
                try:
                    return guarded(**kwargs)
                except (VetoBlocked, ApprovalRequired) as exc:
                    if raise_on_block:
                        raise
                    return exc.for_model()

        GuardedTool.__name__ = GuardedTool.__qualname__ = f"Guarded{type(tool).__name__}"
        guarded_tool = GuardedTool(name=name, description=description, args_schema=schema)
        return guarded_tool

    return [wrap(t) for t in tools]
