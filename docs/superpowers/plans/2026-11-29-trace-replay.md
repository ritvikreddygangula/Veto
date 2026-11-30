# Trace Replay Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Lane A (runner, metrics, CLI; Tasks 1 to 3 in order) runs in an isolated worktree, while the orchestrator writes the labeled traces (Task 4) in parallel. Task 5 (CI gate) runs after both. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `veto test` replays labeled JSONL traces through the real engine and memory store, reports mismatches, a confusion matrix, precision, recall, false-block rate, exact accuracy and per-policy counts, and fails CI on any mismatch or a missed threshold.

**Architecture:**
- `veto.replay.traces` loads and validates JSONL files.
- `veto.replay.runner` replays each run through one `MemoryStore` per file, with a clock driven by each step's time. This is the same `run_state_from` the server uses, so replay and server cannot drift.
- `veto.replay.metrics` computes the summary, and `veto.replay.report` renders text or JSON.

**Tech Stack:** Python 3.12, the existing `veto.engine`, `veto.state.memory` and `veto.policy`.

**Spec:** `docs/BUILD_SPEC.md` sections 13 (`veto test`, exit codes) and 14, and Part 3 in section 20.

## Global Constraints

- Trace fields:
  - required: `run_id` (str), `step` (int >= 1), `tool` (str), `expect` (`allow`, `block` or `require_approval`)
  - optional: `args` (object, default `{}`), `expect_policies` (list of str), `result` (object, default `{}`), `at` (RFC 3339 with an offset), `note` (str)
  - any other field is an error
- Runs are keyed by `(file, run_id)`. The same `run_id` in two files gives two independent runs.
- Within a run, steps replay in ascending `step` order. A duplicate step in one run is an error.
- The default time is `2026-01-01T00:00:00Z` plus `step` seconds. An `at` without an offset is an error.
- An allowed step is reported as `succeeded` with its `result`. Blocked and approval steps are recorded and not reported.
- "Intercepted" means `block` or `require_approval`.
  - precision = TP/(TP+FP)
  - recall = TP/(TP+FN)
  - false-block rate = FP/(expected allow count)
  - exact accuracy = (decision == expect) / total
  - A zero denominator gives `None`, printed as `null`, never NaN.
- A mismatch is either `decision != expect`, or a policy listed in `expect_policies` that is not among the violations.
- Exit codes:
  - 0 when everything matches and the thresholds are met
  - 1 on any mismatch, or a threshold not met. A `None` metric fails any threshold above 0.0.
  - 2 for a usage or load error: bad flags, an invalid policy, an unreadable or invalid trace, or no `.jsonl` files found
- `--traces` takes a file or a directory. A directory is searched recursively for `*.jsonl`, in sorted path order.
- Labels are human-assigned and never derived by running Veto.

## Review Focus

1. **The same `run_id` in two files** gives independent runs, so history from one never satisfies a policy in the other. Test: `test_same_run_id_in_two_files_is_independent` (Task 1).
2. **Steps written out of order in a file** replay sorted. A duplicate step in a run is a load error naming the file and line. Tests: `test_steps_replay_in_order`, `test_duplicate_step_is_error` (Task 1).
3. **Blank lines, CRLF line endings and a trailing newline** are ignored. An invalid JSON line gives an error with the file and line number. Test: `test_blank_lines_and_crlf_ignored`, `test_invalid_json_line_names_line` (Task 1).
4. **No intercept expected and none produced**: precision and recall are `None`, the JSON shows `null`, and `--min-precision 0.5` exits 1 while `--min-precision 0.0` exits 0. Test: `test_zero_denominators_are_null` (Task 2), `test_null_metric_fails_positive_threshold` (Task 3).
5. **A missing expected policy counts as a mismatch even when the decision matches**: the expected decision is `block` for policy X, but Veto blocks for policy Y. Test: `test_missing_expected_policy_is_mismatch` (Task 1).

---

### Task 1 (Lane A): Trace loading and replay

**Files:** create `src/veto/replay/__init__.py`, `src/veto/replay/traces.py` and `src/veto/replay/runner.py`. Tests go in `tests/replay/test_traces.py` and `tests/replay/test_runner.py`; write their own fixtures under `tmp_path`.

**Produces:**
```python
class TraceError(Exception):
    def __init__(self, file: str, line: int | None, reason: str) -> None
    # str(): "<file>:<line>: <reason>" or "<file>: <reason>"

@dataclass(frozen=True, slots=True)
class TraceLine:
    file: str; line: int; run_id: str; step: int; tool: str
    args: dict[str, Any]; expect: str; expect_policies: tuple[str, ...] | None
    result: dict[str, Any]; at: datetime | None; note: str

def load_traces(path: str | Path) -> list[TraceLine]      # TraceError on any problem, including no .jsonl files

@dataclass(frozen=True, slots=True)
class StepOutcome:
    trace: TraceLine
    decision: str
    violations: list[Violation]
    missing_policies: tuple[str, ...]     # from expect_policies, not violated
    @property
    def mismatch(self) -> bool

async def replay(engine: Engine, traces: list[TraceLine]) -> list[StepOutcome]
def replay_sync(engine: Engine, traces: list[TraceLine]) -> list[StepOutcome]   # asyncio.run wrapper
```

- Outcomes come back in the order `(file, run_id, step)`.
- Replay goes through `MemoryStore.check` and `MemoryStore.report_result`. The decide callback calls `engine.evaluate` with `now` set to the step's time. The store's clock returns the same step time, so `created_at` equals `at`.

- [ ] Write the failing tests:
  - **Loading (`test_traces.py`):**
    - `test_loads_spec_example` (the three lines from spec section 14)
    - `test_defaults` (args, result, note, expect_policies)
    - `test_rejects_unknown_field`
    - `test_rejects_bad_expect`
    - `test_rejects_naive_at`
    - `test_rejects_step_zero_and_bool_step`
    - `test_invalid_json_line_names_line`
    - `test_blank_lines_and_crlf_ignored`
    - `test_directory_is_recursive_and_sorted`
    - `test_no_jsonl_files_is_error`
    - `test_duplicate_step_is_error`
  - **Replay (`test_runner.py`, with the starter policies):**
    - `test_spec_example_all_match`
    - `test_steps_replay_in_order`
    - `test_same_run_id_in_two_files_is_independent`
    - `test_result_feeds_later_policies`: a lookup result is reported, so the refund is allowed
    - `test_blocked_step_not_reported_but_counts_as_attempt`: the third identical call is blocked
    - `test_missing_expected_policy_is_mismatch`
    - `test_default_time_is_base_plus_step` (a policy on `now`)
    - `test_explicit_at_is_used`
- [ ] Run `uv run pytest tests/replay -q`. Expected: it fails on import.
- [ ] Implement it. Run `make lint typecheck test`. Expected: exit 0.
- [ ] Commits:
  - `feat: load and validate trace files`
  - `feat: replay traces through the engine and memory store`

### Task 2 (Lane A): Metrics and report

**Files:** create `src/veto/replay/metrics.py` and `src/veto/replay/report.py`. Tests go in `tests/replay/test_metrics.py` and `tests/replay/test_report.py`.

**Produces:**
```python
@dataclass(frozen=True, slots=True)
class Summary:
    total: int; mismatches: int
    confusion: dict[str, dict[str, int]]        # expected -> actual -> count, all 3x3 keys present
    tp: int; fp: int; fn: int; tn: int
    precision: float | None; recall: float | None
    false_block_rate: float | None; exact_accuracy: float | None
    policy_counts: dict[str, int]               # violations per policy id, error=True included, sorted by id
    def to_dict(self) -> dict[str, Any]

def summarize(outcomes: list[StepOutcome]) -> Summary
def render_text(outcomes: list[StepOutcome], summary: Summary) -> str
def render_json(outcomes: list[StepOutcome], summary: Summary) -> str   # {"summary": {...}, "mismatches": [...]}
```

- The text output has one line per mismatch:
  `MISMATCH <file>:<line> run=<run_id> step=<n> tool=<tool> expected=<x> got=<y> policies=<ids or -> missing=<ids or ->`
- Then the summary: total, mismatches, a confusion table with expected rows and actual columns, the metrics as 3-decimal numbers or `null`, and the per-policy counts.

- [ ] Write the failing tests:
  - `test_all_correct_metrics`
  - `test_counts_tp_fp_fn_tn`, with a hand-computed fixture of 2 TP, 1 FP, 1 FN and 3 TN, so precision 2/3, recall 2/3 and false-block rate 1/4
  - `test_block_vs_approval_counts_as_tp_but_not_exact`
  - `test_zero_denominators_are_null` (Review Focus 4)
  - `test_policy_counts_include_errors`
  - `test_text_report_lists_mismatch_line` (the exact format)
  - `test_text_report_prints_null`
  - `test_json_report_round_trips` (`json.loads`, `null` for None)
- [ ] Implement it. Run `make lint typecheck test`. Expected: exit 0.
- [ ] Commits:
  - `feat: compute replay precision, recall and confusion matrix`
  - `feat: render replay results as text or JSON`

### Task 3 (Lane A): `veto test` command

**Files:** modify `src/veto/cli.py` and `tests/test_cli.py` (drop the "not implemented" test for `test`). Create `tests/test_cli_replay.py`.

**Produces:**
- `veto test`:
  - `--policies`: env `VETO_POLICIES`, default `./policies`
  - `--traces`: default `./testdata/traces`
  - `--json`
  - `--min-precision FLOAT`: default 0.0
  - `--min-recall FLOAT`: default 0.0
- Output goes to stdout and errors to stderr, with the exit codes from Global Constraints.

- [ ] Write the failing tests, using tmp trace files:
  - `test_all_match_exits_0`
  - `test_mismatch_exits_1_and_prints_line`
  - `test_json_flag_prints_one_object`
  - `test_bad_trace_exits_2`
  - `test_bad_policies_exits_2`
  - `test_min_precision_not_met_exits_1`
  - `test_null_metric_fails_positive_threshold` (Review Focus 4)
  - `test_min_recall_met_exits_0`
- [ ] Implement it. Run `make lint typecheck test`. Expected: exit 0.
- [ ] Commit: `feat: add veto test command`

### Task 4 (orchestrator, in parallel): Hand-written traces

**Files:** create `testdata/traces/handwritten/` with 4 files and 10 to 20 runs, plus `testdata/fixtures/failing.jsonl` (outside the default trace directory). Delete `testdata/traces/handwritten/.gitkeep`.

- **Labels come from reading the policies, not from running Veto.** Every line gets a `note` saying why the label is what it is.
- The traces cover:
  - **Allows:** the happy path; a lookup then refund after unrelated calls
  - **Refunds:** a refund at exactly 100.0 (allow) and exactly 500.0 (require_approval); a refund of 250 (require_approval); a refund over the cap (block, both policies)
  - **Lookup rules:** a refund with no lookup; a refund for the wrong order; a refund after a failed lookup. The failed-lookup case needs an explicit `result`, and it stays a `succeeded` report, because traces always report `succeeded`. Mark it in the note as a known limit of the trace format.
  - **Email:** an external recipient; a subdomain recipient (block, policy as written); an email missing `to`
  - **Loops:** three identical lookups (the third blocks); blocked attempts counting toward the loop
  - **Odd inputs:** int vs float amounts (500 vs 500.0); a prompt-injection-style note asking the agent to email an outside address
- `failing.jsonl` holds one run whose label is deliberately wrong: a refund with no lookup, labeled `allow`.
- [ ] Commit: `test: add hand-written labeled traces`

### Task 5: CI gate (after both)

**Files:** modify `Makefile` (`replay: uv run veto test --policies ./policies --traces ./testdata/traces`) and `.github/workflows/ci.yml` (`make replay`). Add `tests/test_replay_fixtures.py`:
- `test_handwritten_traces_pass`: exit 0
- `test_failing_fixture_exits_1_with_readable_diff`: exit 1, and stdout contains `MISMATCH` and `expected=allow got=block`

- [ ] Run `make lint typecheck test validate replay`. Expected: exit 0, with the summary printed.
- [ ] Commits:
  - `ci: gate the build on trace replay`
  - `test: prove veto test fails on a wrong label`

### Wrap-up

- [ ] Verify, run the whole-branch review, update PROGRESS.md, write the summary. The human reviews the trace labels (roadmap manual step).
