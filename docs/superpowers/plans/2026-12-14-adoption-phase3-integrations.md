# Phase 3: Integrations Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** an agent built with async code, the OpenAI or Anthropic tool loop, LangChain/LangGraph, CrewAI or any MCP client gets Veto checks in a few lines.

**Architecture:** everything lives in `veto-guard` (client side, `httpx` only). Adapters import their framework lazily. One shared gate function does check, observe logging, hold/wait; sync and async wrappers differ only in how they call it. The MCP proxy is a stdio JSON-RPC pump, no `mcp` dependency.

**Tech Stack:** Python 3.12, httpx, pytest, `langchain-core` (dev only, real class in tests).

**Spec:** [2026-12-14-adoption-roadmap.md](2026-12-14-adoption-roadmap.md), Phase 3.

## Global Constraints

- SDK depends on `httpx` only; adapters import frameworks inside functions (`veto-guard[langchain]`, `[crewai]` extras).
- `veto_guard` never imports `veto` (ruff TID251).
- `make lint typecheck test sdk-test` green before each commit; no Claude co-author; user pushes and merges.
- Defaults never less safe: fail mode stays `closed`.
- Each adapter has one runnable example in `examples/` showing an allowed, a held and a blocked call; tests need no network or API keys.

## Rulings (from the roadmap's open design points)

- Async: `to_thread` around the existing sync client, no second HTTP client. Cost: one thread per check.
- MCP proxy lives in `veto-guard` (console script `veto-mcp-proxy`), not `veto-server`: it runs next to the MCP client, which is not the server's machine, and the SDK already has the retry/fail-mode client. No `veto-server[mcp]` extra. Cost: differs from the roadmap's `veto mcp-proxy` wording.
- Blocked or held MCP calls answer with a normal result `{isError: true, content:[text]}` (model-facing), not a JSON-RPC error, so the model reads why.
- CrewAI is checked against a fake module only (the real package is very large); the report says so.

## Review Focus

1. An async tool cancelled mid-run is reported `failed`, and `CancelledError` still propagates.
2. A model sends malformed JSON arguments, non-object arguments, or an unknown tool name: an error result for that call, the loop continues, Veto is not asked about an unknown tool.
3. MCP: a JSON-RPC batch array can hide a `tools/call`: it is rejected, never forwarded.
4. MCP: a `tools/call` notification (no id) is checked too; blocked ones are dropped; ids `1` and `"1"` are different.
5. MCP: Veto down in closed mode refuses the call; child exit ends the proxy with its exit code; a tool name Veto rejects (bad characters) is refused with a message.

### Task 1: Async guard
**Files:** Modify `sdk/python/veto_guard/guard.py`; Test `sdk/python/tests/test_async_guard.py` (update `test_guard.py` where it asserts the old TypeError).
**Interfaces:** Produces `Run.guard` that returns an `async def` wrapper for coroutine functions; `_gate(run, name, payload, wait, on_pending) -> Decision | None` (None = ran unchecked under fail_mode=open).
- [ ] Tests: allowed async tool runs and reports `succeeded`; block raises `VetoBlocked` and the body never runs; held raises `ApprovalRequired`; `wait_for_approval` approved path runs; tool exception reports `failed`; cancellation reports `failed` and re-raises (Review Focus 1); two guarded calls gather concurrently; async generators still raise TypeError.
- [ ] Run, see red. Implement `_gate`; sync path calls it directly, async path `await asyncio.to_thread(_gate, ...)`. Green. Commit `feat: guard async tools`.

### Task 2: Tool-loop helpers
**Files:** Create `sdk/python/veto_guard/tools.py`; export in `__init__`; Test `tests/test_tools.py`.
**Interfaces:** `protect(run, tools: Mapping[str, Callable], **guard_kwargs) -> dict[str, Callable]`; `run_tool_calls(run, tool_calls, tools) -> list[dict]` and `arun_tool_calls` (same, awaits async tools). OpenAI input `{"id","type":"function","function":{"name","arguments":<json str>}}` gives `{"role":"tool","tool_call_id","content"}`; Anthropic input `{"type":"tool_use","id","name","input"}` gives `{"type":"tool_result","tool_use_id","content","is_error"}`. Objects with attributes work as well as dicts. Blocked or held content is `for_model()`.
- [ ] Tests: both shapes allowed/blocked/held; malformed JSON, non-object args, unknown tool (Review Focus 2); tool exception gives error content with the exception type only; `VetoUnavailable` gives a refusal message; non-tool_use Anthropic blocks skipped; attribute-style objects; result order kept.
- [ ] Red, implement, green. Example `examples/tool_loop.py`. Commit `feat: tool loop helpers`.

### Task 3: LangChain and LangGraph
**Files:** Create `sdk/python/veto_guard/langchain.py`; Test `tests/test_langchain_adapter.py`; example `examples/langchain_tools.py`; dev dependency `langchain-core`; extra `langchain`.
**Interfaces:** `protect_tools(run, tools: Sequence[BaseTool]) -> list[BaseTool]`, same name/description/args_schema, sync and async paths guarded.
- [ ] Tests with real `langchain_core.tools.StructuredTool`: allowed, blocked raises `VetoBlocked`, held, async `ainvoke`, schema and name preserved. Red, implement, green. Commit `feat: langchain adapter`.

### Task 4: CrewAI
**Files:** Create `sdk/python/veto_guard/crewai.py`; Test `tests/test_crewai_adapter.py` (fake `crewai.tools.BaseTool` in `sys.modules`); example; extra `crewai`.
**Interfaces:** `protect_tools(run, tools) -> list` returning tools whose `_run` is guarded, same name, description, args_schema.
- [ ] Tests with the fake: allowed, blocked, held, metadata kept, missing crewai gives a clear ImportError. Red, implement, green. Commit `feat: crewai adapter`.

### Task 5: MCP proxy
**Files:** Create `sdk/python/veto_guard/mcp_proxy.py`; console script `veto-mcp-proxy`; Test `tests/test_mcp_proxy.py` (fake child: a small Python stdio script); example `examples/mcp_proxy_demo.py`.
**Interfaces:** `veto-mcp-proxy [--url U] [--agent-id A] [--fail-open] -- <command...>`; `run_proxy(argv...) -> int`.
- [ ] Tests: `tools/call` allowed is forwarded and its result reported; blocked and held answer `isError` result with the model text and the child never sees the call; non-`tools/call` messages pass through unchanged; batches rejected (Review Focus 3); notifications and id types (4); Veto down closed/open, bad tool name, child exit code (5). Red, implement, green. Commit `feat: mcp proxy`.

### Task 6: Done-when, docs, version
- [ ] `tests/test_done_when_integrations.py` (root, real server in-process): each adapter shows allowed, held, blocked. README section "Integrations"; sdk README; `PROGRESS.md`; D-059; bump `veto-guard` to 0.4.0 (`pyproject.toml`, `__version__`). Full gates, whole-branch self-review.
