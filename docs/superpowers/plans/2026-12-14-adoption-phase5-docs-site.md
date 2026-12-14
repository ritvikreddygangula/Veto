# Phase 5: Docs site and public numbers Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** a visitor can follow a 5-minute quickstart whose every command is proven to run, find one page per integration, the rules reference and a dashboard tour, see the public numbers with the command that reproduces each, and the README is short.

**Architecture:** the existing Astro site (`ui/`, deployed by `site.yml`). `/start/` stays the quickstart page but is rendered from `ui/src/data/quickstart.json`; `scripts/check_quickstart.py` runs the same file's commands in a clean venv. Everything else is Markdown under `ui/src/pages/docs/` in one `Doc` layout (sidebar, same design language). The numbers page is generated from the benchmark docs by `build_data.py`.

**Tech Stack:** Astro 7 (Markdown pages, shiki), Playwright + axe in `ui/tests`, Python 3.12 for the check script, GitHub Actions.

**Spec:** [2026-12-14-adoption-roadmap.md](2026-12-14-adoption-roadmap.md), Phase 5.

## Global Constraints

- No CDN, no remote requests from the site; pages work without JavaScript (existing site tests enforce this).
- No invented numbers: the numbers page shows only what `docs/BENCHMARKS.md` and `docs/EVAL_LOG.md` say, with the command that makes each.
- Same design language as the product page (`ui/DESIGN.md`): square corners, `line` orange only for the line, light and dark themes.
- `make lint typecheck test sdk-test` and, in `ui/`, `npm run check && npm run build && npm test` green before each commit; no Claude co-author line; the user pushes and merges.
- Merging to `main` deploys the site (site.yml). The quickstart says `pip install veto-server`, which is not on PyPI yet: publishing it is a prerequisite and goes in the report.

## Rulings

- `/start/` is the quickstart (kept, its 7 tests stay valid), rebuilt from `quickstart.json`. No `/docs/quickstart/` duplicate.
- `jury` is not run: the user said no jury pass (Phase 2 reply); the self-check is the site's own axe, overflow and theme tests.
- CI proves the quickstart in two modes: from wheels built out of the checkout (every PR) and from PyPI (manual `workflow_dispatch`, and the one to run after publishing). A scheduled PyPI run would be red until `veto-server` is published.
- Docs pages are Markdown, moved from the README with their text intact; the README keeps what it is, a 5-minute start and links.

## Review Focus

1. The quickstart cannot drift: the page and the CI check read the same JSON, and a test fails if a runnable block is not executed.
2. The README loses nothing: every old section heading exists on a docs page, and every README link into the site resolves to a built page.
3. Docs pages: one h1, keyboard-reachable sidebar with the current page marked, no horizontal overflow at 390px, readable in both themes (axe), no external request, content present without JS.
4. The numbers page equals the source docs (a test compares the generated JSON to the markdown tables).
5. A rule field added to the loader but not to the rules reference fails a test.

### Task 1: Docs shell
**Files:** Create `ui/src/layouts/Doc.astro`, `ui/src/data/docs.ts` (ordered groups of `{slug,title}`), `ui/src/pages/docs/index.md`; modify `Base.astro` (nav gains Docs, `current` gains `'docs'`), `site.css`; Test `ui/tests/docs.test.mjs`.
- [ ] Tests (red first): `/docs/` and every slug in `docs.ts` load with one h1 and the sidebar; current page has `aria-current="page"`; no external requests; no horizontal overflow at 390px; axe has no serious or critical violations in light and dark; content present with JS disabled; sidebar reachable by keyboard.
- [ ] Implement, green, commit `feat: docs shell`.

### Task 2: Quickstart that is proven
**Files:** Create `ui/src/data/quickstart.json`, `scripts/check_quickstart.py`, `.github/workflows/quickstart.yml`, `tests/test_quickstart_check.py`; modify `ui/src/pages/start.astro` to read the JSON.
**Interfaces:** each block may carry `"run": "bash" | "background" | "python" | "expect"`; `check_quickstart.py [--wheels DIR | --pypi] [--port N]` exits non-zero on the first failing block and prints it.
- [ ] Tests: JSON schema (every step has id/title/text/blocks; `run` values valid); the check script runs a fake two-step quickstart; a block marked runnable that the script skips fails; the built page shows exactly the JSON's blocks.
- [ ] Flow: `pip install veto-server veto-guard`, `veto init`, `veto serve` (background), the SDK snippet (expect: blocked), `veto validate`, observe mode. Run it for real against freshly built wheels in a clean venv. Workflow: PR/push runs wheels mode; `workflow_dispatch` input `source: wheels|pypi`.
- [ ] Commit `feat: quickstart that CI runs`.

### Task 3: Docs content
**Files:** Create `ui/src/pages/docs/*.md`: `observe-mode`, `rules`, `rule-assistant`, `versions`, `trusted-context`, `approvals`, `shadow-testing`, `suggestions` (suggestions + automatic activation), `deploying`, `dashboard` (tour with screenshots from `ui/scripts/shoot_dashboard.mjs`, images in `ui/public/docs/`), `integrations/tool-loop`, `integrations/langchain`, `integrations/crewai`, `integrations/mcp-proxy`; Test `tests/test_docs_pages.py`.
- [ ] Tests: every old README H2 (listed in the test) is a heading on some docs page; every key in `veto.policy.loader._KEYS` appears in `rules.md`; every page in `docs.ts` exists and every `.md` page is in `docs.ts`; no page links to a missing page.
- [ ] Move text from the README (mechanical), write the four integration pages from the Phase 3 README table and examples, the dashboard tour, the rules reference (adds `fix`, `locked`, `on_error`). Commit per group.

### Task 4: Public numbers
**Files:** Modify `ui/scripts/build_data.py` (export the benchmark tables and eval rows), regenerate `veto.json`; Create `ui/src/pages/numbers.astro`; Test in `ui/tests/docs.test.mjs` and `tests/test_ui_data.py`.
- [ ] Tests: each number on the page appears in the source markdown table; each section shows its rerun command (`make bench`, `make loadtest`, `uv run veto test ...`, `make replay`); caveats from the source are on the page. Implement, commit `feat: public numbers page`.

### Task 5: README, decisions, gates
- [ ] README cut to: what it is, 5-minute start, observe first, links to every docs page (about 70 lines); `tests/test_docs_pages.py` checks its links. D-061, PROGRESS. Full gates including `ui/` check, build, test; `uv build` plus the quickstart check once more; whole-branch self-review.
