# Adoption roadmap: make Veto easy to start and easy to see

> **For agentic workers:** this is the index. Each phase below gets its own detailed plan (written with superpowers:writing-plans) on its own branch right before it starts. Phase 1's plan is [2026-12-14-adoption-phase1-start.md](2026-12-14-adoption-phase1-start.md). Use superpowers:executing-plans or superpowers:subagent-driven-development per phase.

**Goal:** a stranger goes from "heard of Veto" to "a bad call was blocked and I saw it" in 5 minutes, without cloning the repo or using a terminal for approvals.

**Why:** the comparison with Salus ([demonstration/veto-vs-salus.html](../../../demonstration/veto-vs-salus.html), local only) shows the engine is not the gap. The gap is install friction, no dashboard, no observe mode, few integrations.

**Tech stack (unchanged):** Python 3.12, FastAPI, CEL, Postgres or memory store, vanilla JS for the UI, hatchling, uv.

## Decisions taken (from the user, 2026-12-14)

- In: observe mode, one-command install, `veto init`, published Docker image, built-in dashboard, per-call receipt page, admin context, MCP proxy, OpenAI/Anthropic tool-loop helper, LangChain/LangGraph/CrewAI adapters, `fix:` on rules, docs site, public numbers.
- **Not now:** HTTP gateway for voice agents (Vapi, Retell). TypeScript SDK (Python only for now).
- **Later, as the next major change:** hosted Veto. See [later-hosted-veto.md](later-hosted-veto.md). Nothing in phases 1 to 5 builds it, but they must not block it (rule 4 below).

## Global constraints

1. Every phase: branch off latest `main`, small commits, `make lint typecheck test sdk-test` green before each commit, no Claude co-author line, the user pushes and merges.
2. Defaults never get less safe: `VETO_MODE` defaults to `enforce`; the dashboard needs the admin token; nothing opens a port beyond `127.0.0.1` by default.
3. The SDK stays dependency-light (`httpx` only). Framework adapters import their framework lazily and live behind optional extras (`veto-guard[langchain]`).
4. Hosted-ready: no new global singletons in server code, and every new table or query takes its scope from one place (the store), so a `tenant_id` can be added later without a rewrite.
5. New API errors follow the existing rules: never 422, 400 `invalid_request`, admin routes need the bearer token.

## Phase protocol (every phase, in this order)

**At the start of each phase**
1. Invoke `superpowers:using-superpowers`, then follow the skills it points to. Re-read the Global constraints and the phase's Review Focus before touching code.
2. `git checkout main`, pull, branch `type/topic` off it.
3. `superpowers:brainstorming` only where the phase has an open design question (phase 2 tasks 4 and 5, phase 3 task 5). Otherwise go straight to `superpowers:writing-plans` and write the phase's detailed plan, carrying over every rule written here.
4. Execute with `superpowers:executing-plans` (or `subagent-driven-development` if the user asks), under `superpowers:test-driven-development`: a test written and watched failing before each change.
5. `superpowers:systematic-debugging` on any failure, `superpowers:verification-before-completion` before any "done", then a whole-branch `code-review` before the PR.
6. `superpowers:finishing-a-development-branch` last. The user pushes and merges.

**At the end of each phase** the report to the user is short and has exactly these parts:
- **What changed:** 3 to 5 lines, in plain words.
- **How to see it:** the exact commands or the page to open, in order, copy-paste ready, run by me first so they are known to work. Anything I could not run is named.
- **What only you can do:** push, merge, tokens, tags.
- **Not covered:** what was not tested.
For a visual phase (2, and any phase with a page), I also add or update a page under `demonstration/` the user can open, as with `what-changed.html`.

## Order and dependencies

```
P1 Start in 2 minutes ──► P2 See what is happening ──┐
        │                                            ├──► P5 Trust (docs, numbers)
        ├──► P3 Plug into what people use ───────────┤
        └──► P4 Help the agent recover ──────────────┘
```

P1 first (everything else needs observe mode and a real package). P3 and P4 are independent of P2 and can run in parallel with it, but only if the user really runs two branches at once.

## Phase 1: Start in 2 minutes (branch `feat/easy-start`)

Detailed plan: [2026-12-14-adoption-phase1-start.md](2026-12-14-adoption-phase1-start.md).

| Task | Deliverable | Proof |
|---|---|---|
| 1 | Observe mode: `VETO_MODE=observe` records what rules decided, never blocks or holds | tests on both stores; done-when test |
| 2 | Server published as `veto-server` (console scripts `veto` and `veto-server`), starter rules inside the wheel, zero-config `veto serve` | wheel built in CI and run in a clean venv |
| 3 | `veto init` writes rules, `.env` with a random admin token, prints the 3 lines to paste | CLI tests |
| 4 | Docker image on GHCR on tag | workflow, smoke run in CI |

Done when: on a clean machine, `uvx --from veto-server veto init && uvx --from veto-server veto serve` plus the 4-line Python snippet blocks a refund of 900 and records it.

## Phase 2: See what is happening (branch `feat/dashboard`)

Needs P1 (the dashboard shows "would have blocked").

| Task | Deliverable | Notes |
|---|---|---|
| 1 | `GET /v1/admin/calls` (list, filter by tool, decision, run, since) and `GET /v1/admin/calls/{id}` (full receipt: args, rules fired, history seen, decision, observed decision, approval, result) | admin only; args are returned only here, as for approvals today |
| 2 | Static dashboard served at `/ui`, files inside the package (`src/veto/ui/`), same-origin so no CORS | **Designed with the `awwwards` skill** (see below). Starts from `demonstration/what-changed.html` for behaviour; text-only DOM helper, no innerHTML with server data; token kept in `sessionStorage`; `Content-Security-Policy: default-src 'self'` |
| 3 | Views: Held (approve/deny), Calls (table + receipt drawer), Rules (versions, rollback), Suggestions and Auto (existing endpoints) | one page per view, no build step |
| 4 | Admin context on a held call: "3rd refund from this user in 7 days", amounts, earlier decisions. Source of the user is trusted `context.user_id` only | spec first, see [plans-12-14.md](plans-12-14.md) item 1 (on branch `chore/ignore-demonstration` until merged) |
| 5 | Repeated-decision hint: after N identical admin decisions, offer a CEL rule via the existing suggestion flow | plans-12-14.md item 2; goes through shadow, never straight to live |

**UI quality bar (user requirement: "the UI must be so good").** Before any dashboard code, invoke the `awwwards` skill (and `impeccable` or `frontend-design` for the critique and polish passes) and follow its process: concept and art direction, type, motion, real content (the demo data must look like a real support team's day, not "foo"), accessibility, performance, then visual QA in a real browser with screenshots at desktop and phone width, and a `jury` score of the finished pages with the ranked fix list worked through. One ruling to write down in the phase plan: the skill defaults to Next.js, but the dashboard ships inside the Python wheel, so it stays static HTML, CSS and vanilla JS with no build step, which that skill allows ("or the stack the project already uses"). Fonts and any assets are bundled, not loaded from a CDN, so the dashboard works offline and the CSP stays `default-src 'self'`.

Done when: a person who never opened a terminal can approve a held refund, open its receipt, and roll back a rule from the browser. Test: a Playwright-free check using the existing Chrome-driven script is not enough for CI, so add API-level tests for every endpoint and a static test that every JS file has no `innerHTML` with data.

## Phase 3: Plug into what people use (branch `feat/integrations`)

Independent of P2.

| Task | Deliverable |
|---|---|
| 1 | `Run.guard_async` / async-aware `guard` (today it raises TypeError on async functions; LangGraph and CrewAI tools are often async) |
| 2 | `veto_guard.tools.protect(run, tools: dict[str, Callable])` returning guarded callables, plus `run_tool_calls(run, tool_calls, tools)` for OpenAI and Anthropic tool-call message shapes. No vendor import |
| 3 | `veto_guard.langchain`: wrap a `BaseTool`/list of tools. LangGraph uses these same tools, so it is covered; one example each. Extra: `veto-guard[langchain]` |
| 4 | `veto_guard.crewai`: wrap a CrewAI tool. Extra `veto-guard[crewai]` |
| 5 | `veto mcp-proxy -- <command>`: stdio MCP proxy that checks every `tools/call` with `/v1/check`, forwards on allow, returns an MCP error with the model-facing message on block or held. Extra `veto-server[mcp]`. Config snippet for Claude Desktop in the README |

Each adapter ships with one runnable example under `examples/` and a test that uses a fake framework object, so CI needs no network and no API keys. Version bumps: `veto-guard` minor per phase (the existing publish-sdk workflow publishes on bump).

Done when: the example for each framework runs against a local server and shows an allowed, a held and a blocked call.

## Phase 4: Help the agent recover (branch `feat/rule-fix-hint`)

Small and independent.

| Task | Deliverable |
|---|---|
| 1 | Optional `fix:` on a rule: `{tool: lookup_order, hint: "Look up this order first."}`. Loader, dump, diff (`_FIELDS`), policy models, JSON schema in docs |
| 2 | `/v1/check` violations carry `fix`; stored on the call; shadow and replay unaffected |
| 3 | SDK `Violation.fix`; `for_model()` appends "Next step: call lookup_order. Look up this order first." when present. Make `message` the model-facing text by default |
| 4 | Starter rules get `fix:` where a next step exists (refund needs lookup) |

Policy version ids change when rule text changes: that is expected. Done when: with `fix:` on the lookup rule, the Ollama chat demo's model calls `lookup_order` by itself after one block.

## Phase 5: Trust (branch `docs/quickstart-site`)

| Task | Deliverable |
|---|---|
| 1 | Docs pages on the existing Astro site (same design language as the dashboard; run `jury` on it before the PR) (`ui/`, deployed by `site.yml`): 5-minute quickstart, one page per integration from P3, rules reference, dashboard tour |
| 2 | Public numbers page from [docs/BENCHMARKS.md](../../BENCHMARKS.md) and [docs/EVAL_LOG.md](../../EVAL_LOG.md), with the command to rerun them |
| 3 | README cut to: what it is, 5-minute start, link to docs. The long feature sections move to docs |

Done when: every command on the quickstart page is run by a CI job against the published packages.

## Deferred

- Voice-agent HTTP gateway, TypeScript SDK: not planned.
- Hosted Veto: [later-hosted-veto.md](later-hosted-veto.md), starts after phase 5.

## Review Focus

- Observe mode must never leak into enforcement: a held call in observe mode must not create an approval; `warn` stays a warning.
- `history` semantics in observe mode: an observed-block call counts as having run, as it really did. Pin this with a test.
- The dashboard must never render server data as HTML (tool names and args are attacker-controlled by the agent).
- `veto init` must not overwrite an existing `.env` or rules file, and must write `.env` as 0600.
- The MCP proxy must fail closed: if Veto is unreachable, the tool call is refused unless `--fail-open` is passed.
