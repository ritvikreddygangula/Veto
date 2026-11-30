# Project Scaffold Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (this branch is sequential and small) or superpowers:subagent-driven-development. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Python package `veto` that installs with uv, runs `veto serve` answering `GET /healthz`, logs JSON, has lint, typecheck and test commands, and CI that runs the same commands.

**Architecture:** src layout. `veto.cli.main` dispatches subcommands with argparse. `veto.api.app.create_app()` builds the FastAPI app. `veto serve` runs uvicorn programmatically with Veto's own JSON logging.

**Tech Stack:** Python 3.12 (uv-managed), hatchling, FastAPI, uvicorn, cel-expr-python==0.1.4, pytest, pytest-asyncio, httpx, ruff, mypy.

**Spec:** `docs/BUILD_SPEC.md` (sections 5, 6, 7, 13, Part 0). Roadmap: `docs/superpowers/plans/2026-11-29-veto-roadmap.md`.

## Global Constraints

- `requires-python = ">=3.12"`, with `.python-version` set to `3.12`.
- Runtime deps now: `fastapi`, `uvicorn`, `cel-expr-python==0.1.4`. Others arrive with the branch that needs them.
- Dev deps now: `pytest`, `pytest-asyncio`, `httpx`, `ruff`, `mypy`.
- Default bind `127.0.0.1:8080`. Docs routes off (`docs_url=None`, `redoc_url=None`, `openapi_url=None`).
- No emojis, no em dashes in docs or comments.

## Review Focus

1. `veto serve` with a port already in use: exits non-zero with a readable message, not a traceback. Test: `test_serve_port_in_use_exits_nonzero`.
2. `veto` with no subcommand: prints usage and exits 2. Test: `test_no_subcommand_exits_2`.
3. SIGTERM during serve: exits 0 within 5 seconds. Test: `test_serve_answers_healthz_and_stops_on_sigterm`.
4. A log record with a non-JSON-serializable extra such as a `set` or a `datetime` does not crash logging. Test: `test_json_formatter_handles_unserializable_extra`.
5. The `cel_expr_python` wheel installs on this platform. Test: `test_cel_expr_python_evaluates`.

---

### Task 1: Package metadata and environment

**Files:**
- Create: `pyproject.toml`, `.python-version`, `uv.lock` (generated), `LICENSE` (MIT, 2026, ritvikreddygangula), `src/veto/__init__.py` (`__version__ = "0.0.1"`)
- Modify: `.gitignore` (add `dist/`, `build/`, `.mypy_cache/`, `.hypothesis/`, `.benchmarks/`, `.coverage`, `htmlcov/`)
- Test: `tests/test_package.py`

**Produces:** an importable `veto` with `veto.__version__: str`. The console script `veto = "veto.cli:main"` gets declared now and implemented in Task 2. Pytest config: `asyncio_mode = "auto"`, `testpaths = ["tests"]`, marker `integration`. Ruff: line length 100, rules `E,F,I,B,UP,SIM,RUF`. Mypy: `strict = true` for `veto.engine.*` and `veto.policy.*`, defaults elsewhere.

- [ ] Write `tests/test_package.py::test_version_is_string`, which asserts `isinstance(veto.__version__, str)`, and `test_cel_expr_python_evaluates`, which asserts `cel.NewEnv(variables={}).compile("1 + 1 == 2").eval().value() is True`.
- [ ] Run `uv python install 3.12 && uv sync` and then `uv run pytest -q`. Expected: 2 passed.
- [ ] Commit: `chore: add package metadata, MIT license and uv environment`

### Task 2: CLI, healthz and JSON logging

**Files:**
- Create: `src/veto/cli.py`, `src/veto/api/__init__.py`, `src/veto/api/app.py`, `src/veto/logging.py`
- Test: `tests/test_cli.py`, `tests/api/test_health.py`, `tests/test_logging.py`

**Interfaces (produced):**
- `veto.cli.main(argv: list[str] | None = None) -> int`. Subcommands `serve`, `validate` and `test`. `validate` and `test` print `not implemented yet` to stderr and return 2 until later branches add them.
- `veto.cli.parse_addr(addr: str) -> tuple[str, int]` splits `host:port`. A bad value raises `ValueError` with the bad value in the message.
- `veto.api.app.create_app() -> fastapi.FastAPI`. `GET /healthz` returns 200 `{"status": "ok"}`.
- `veto.logging.JsonFormatter(logging.Formatter)` emits one JSON object per line with `ts` (RFC 3339 UTC), `level`, `logger`, `msg`, plus any `extra` fields. Unserializable values go through `str`.
- `veto.logging.configure_logging(level: str = "INFO") -> None` attaches the formatter to the root logger and to the uvicorn loggers.

Steps:
- [ ] Write tests:
  - `test_health.py::test_healthz_ok` goes through `httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()))` and asserts status 200 with body `{"status": "ok"}`.
  - `test_docs_routes_disabled` asserts that `/docs` and `/openapi.json` return 404.
  - `test_cli.py::test_no_subcommand_exits_2`.
  - `test_parse_addr` covers `"127.0.0.1:8080"` giving `("127.0.0.1", 8080)`, and `"nope"` raising `ValueError`.
  - `test_validate_not_implemented_returns_2`.
  - `test_logging.py::test_json_formatter_fields` and `test_json_formatter_handles_unserializable_extra`.
- [ ] Run `uv run pytest -q`. Expected: these fail on import.
- [ ] Implement them. `serve` calls `configure_logging()` and then `uvicorn.Server(uvicorn.Config(create_app(), host, port, log_config=None)).run()`. It returns 0 on a clean exit. If the bind fails, it logs one error line and returns 1.
- [ ] Run `uv run pytest -q`. Expected: all pass.
- [ ] Write `tests/test_serve.py`, marked `integration`:
  - `test_serve_answers_healthz_and_stops_on_sigterm` starts `veto serve --addr 127.0.0.1:<free port>` as a subprocess, polls `/healthz` for up to 10 seconds, sends SIGTERM, and asserts exit code 0 within 5 seconds.
  - `test_serve_port_in_use_exits_nonzero` holds a socket on the port and asserts a non-zero exit, with no `Traceback` in stderr.
- [ ] Run `uv run pytest -q -m integration`. Expected: 2 passed.
- [ ] Commits, in this order:
  - `feat: add JSON log formatter`
  - `feat: add healthz endpoint`
  - `feat: add veto CLI with serve command`
  - `test: cover serve startup, shutdown and port conflicts`

### Task 3: Makefile and CI

**Files:**
- Create: `Makefile`, `.github/workflows/ci.yml`

**Produces:**
- **Make targets:** `install` (`uv sync`), `lint` (`ruff check` plus `ruff format --check`), `format`, `typecheck` (`mypy src`), `test` (all tests, including integration), `run` (`veto serve`), `validate`, `replay`, `sdk-test`. `validate`, `replay` and `sdk-test` echo that the command arrives in a later branch and exit 0. The real commands replace them later.
- **CI:** on push and pull_request, on ubuntu-latest. Steps: `astral-sh/setup-uv`, then Python 3.12, then `make install lint typecheck test`.

Steps:
- [ ] Run `make install lint typecheck test` locally. Expected: exit 0.
- [ ] Validate the workflow YAML: `uv run python -c "import yaml,sys; yaml.safe_load(open('.github/workflows/ci.yml'))"` with `pyyaml` via `uv run --with pyyaml`. Expected: no error.
- [ ] Commit: `ci: add Makefile and GitHub Actions workflow`

### Task 4: Decisions log and folder layout

**Files:**
- Create: `docs/DECISIONS.md` (D-001 to D-009 from spec section 22, dated 2026-11-29), and `.gitkeep` in `policies/`, `testdata/traces/handwritten/`, `testdata/traces/generated/`, `sdk/python/`, `sim/`, `examples/`, `loadtest/`
- Modify: `README.md` (one paragraph saying what Veto is, plus `make install` and `make run`)

- [ ] Check that every decision has the Context, Options, Chosen, Reason and Revisit-when fields: `grep -c "^Reason:" docs/DECISIONS.md` should print 9.
- [ ] Commits:
  - `docs: seed design decisions log`
  - `chore: add project folder layout`
  - `docs: describe veto in the README`

### Wrap-up (roadmap steps 4 to 7)

- [ ] Run `make lint typecheck test` and keep the output.
- [ ] Dispatch the whole-branch reviewer and fix its findings in new commits.
- [ ] Update `PROGRESS.md`. Commit: `docs: update progress`.
- [ ] Write the end-of-branch summary.
