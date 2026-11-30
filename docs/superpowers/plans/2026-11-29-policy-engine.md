# Policy Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Lanes A and B run in parallel (superpowers:dispatching-parallel-agents) in isolated worktrees. Tasks 3 to 5 run in order after both lanes land. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Load YAML policies, compile their CEL expressions once, and decide `allow`, `block`, or `require_approval` for a tool call given the run's history. Add a `veto validate` command.

**Architecture:**
- `veto.policy` is pure YAML loading and validation: it returns a `PolicySet` with a version hash.
- `veto.engine.cel` is the only module that imports `cel_expr_python`.
- `veto.engine.engine.Engine` compiles a `PolicySet` through that adapter and evaluates calls. No I/O, no async, never raises.

**Tech Stack:** Python 3.12, cel-expr-python==0.1.4, pyyaml, hypothesis, pytest-benchmark, pytest, mypy (strict on `veto.policy` and `veto.engine`).

**Spec:** `docs/BUILD_SPEC.md` sections 8, 8.1, 8.2, 10, 11, 13 (`validate`), 17, and Part 1. Roadmap: `docs/superpowers/plans/2026-11-29-veto-roadmap.md`.

## Global Constraints

- `cel_expr_python` is imported only in `src/veto/engine/cel.py`.
- `veto.policy` and `veto.engine` pass `mypy --strict`, with no I/O in `veto.engine` beyond logging.
- `yaml.safe_load` only.
- Policy id pattern `^[a-z0-9_-]+$`. Effects are `block`, `require_approval`, `warn`. `on_error` is `violate` (default) or `ignore`.
- Policy version: SHA-256 over each file, in sorted order, of `name + b"\0" + bytes + b"\0"`, where `name` is the file's basename. Displayed as `sha256:` plus the first 12 hex chars.
- `--slow-eval-warn` default is 50 ms (D-009). No evaluation timeout.
- `policies/starter.yaml` is byte-for-byte the YAML in spec section 8.2.
- No emojis or em dashes in code comments or docs.

## Probe results that shape this plan

Run against cel-expr-python 0.1.4 on 2026-11-29. Lane B's tests lock these in.

- `call.args.amount > 500.0` compiles with return type `BOOL`. It gives `False` for `500` (int) and `500.0`, and `True` for `501` (int). Mixed int and double comparison works natively, so **no number normalization**.
- A bare `call.args.amount` compiles with return type `DYN`.
- A missing key does not raise. It returns a value whose `type()` is `ERROR`, with text `NOT_FOUND: Key not found in map : "amount"`.

## Review Focus

1. **Int vs float** (roadmap item 1): `amount: 500` and `500.0` give the same decision under every starter policy, and so do `100` and `100.0`. Test: `test_int_and_float_amounts_decide_the_same` (Task 3).
2. **A policy file that is valid YAML but the wrong shape** (empty file, a list at top level, `policies: null`, `tools: issue_refund` as a string): each gives a `PolicyError` naming the file, never a `TypeError` and never iterating a string as characters. Tests: `test_rejects_wrong_shapes` (Task 1).
3. **An integer arg too large for int64** (`10**30`, which Python's `json` accepts): evaluation of the policies that read it errors, `on_error: violate` turns that into a violation, and `evaluate` does not raise. Test: `test_huge_int_arg_fails_closed` (Task 3).
4. **`on_error: ignore` on one policy**: when its expression errors, only that policy is skipped, and the other policies still decide. Test: `test_on_error_ignore_skips_only_that_policy` (Task 3).
5. **The same policy id in two files**: the error names both files. Test: `test_duplicate_id_across_files_names_both` (Task 1).

---

### Prep commit (orchestrator, before the lanes)

Files:
- Modify `pyproject.toml`: add the runtime dep `pyyaml`. Add dev deps `types-PyYAML`, `hypothesis` and `pytest-benchmark`. Add `--benchmark-skip` to pytest `addopts`.
- Create the empty `__init__.py` files in `src/veto/policy/` and `src/veto/engine/`, and the empty `tests/policy/` and `tests/engine/` directories.
- Modify `Makefile`: add a `bench` target (`uv run pytest tests/bench --benchmark-only --benchmark-enable`).

Commit: `chore: add policy engine dependencies and package skeleton`.

---

### Task 1 (Lane A): Policy loading and validation

**Files:**
- Create: `src/veto/policy/errors.py`, `src/veto/policy/models.py`, `src/veto/policy/loader.py`
- Modify: `src/veto/policy/__init__.py` (re-export the public names below)
- Test: `tests/policy/test_loader.py`, `tests/policy/test_version.py`

**Interfaces (produced):**
```python
class PolicyError(Exception):
    def __init__(self, file: str, policy_id: str | None, reason: str) -> None
    file: str; policy_id: str | None; reason: str
    # str(): "<file>: policy <id>: <reason>", or "<file>: <reason>" when policy_id is None

Effect = Literal["block", "require_approval", "warn"]
OnError = Literal["violate", "ignore"]

@dataclass(frozen=True, slots=True)
class Policy:
    id: str
    description: str          # "" if absent
    tools: tuple[str, ...]
    effect: Effect
    violation: str            # the CEL source text
    message: str
    on_error: OnError         # "violate" if absent
    source: str               # path of the file it came from, as given

@dataclass(frozen=True, slots=True)
class PolicySet:
    policies: tuple[Policy, ...]   # in load order: files sorted by name, then order in file
    version: str                   # "sha256:" + 12 hex

def load_policies(path: str | Path) -> PolicySet
```

Rules (spec section 8):
- `path` can be a file or a directory. A directory loads `*.yaml` and `*.yml` sorted by name. A directory with no such files is a `PolicyError(file=<dir>, None, "no .yaml or .yml files")`. A missing path is a `PolicyError` with reason `not found`.
- A file must be a mapping with `version == 1` and `policies` as a list (an empty list is allowed).
- Allowed policy keys: `id`, `description`, `tools`, `effect`, `violation`, `message`, `on_error`. Any other key gives `unknown key '<k>'`.
- `id`: str matching the pattern. `tools`: a non-empty list of non-empty str. `violation`: a non-empty str. `message`: a non-empty str. `description`: str if present. Each type error names the field: `'tools' must be a non-empty list of strings`.
- A duplicate id gives `PolicyError(file=<second file>, id, "duplicate id, first defined in <first file>")`.
- Invalid YAML gives `PolicyError(file, None, "invalid YAML: <first line of the yaml error>")`.

- [ ] **Step 1: write failing tests** in `tests/policy/test_loader.py`, using `tmp_path` to write files:
  - `test_loads_single_file`: two policies. Fields match, the defaults are `description=""` and `on_error="violate"`, and `tools` is a tuple.
  - `test_loads_directory_in_sorted_order`: files `b.yaml` and `a.yml`. The policies from `a.yml` come first, and `README.md` is ignored.
  - `test_rejects_wrong_shapes`, parametrized over file contents: an empty file, `- 1`, `version: 2\npolicies: []`, `version: 1\npolicies: null`, a policy with `tools: issue_refund`, a policy with `tools: []`, and a policy with `effect: deny`. Each raises `PolicyError` with `.file` equal to the file path. `TypeError` must never escape.
  - `test_rejects_bad_id` (`Bad ID`), `test_rejects_unknown_key` (`efect: block`, where the reason contains `efect`), `test_rejects_empty_message`, `test_rejects_bad_on_error`.
  - `test_duplicate_id_across_files_names_both`: `str(err)` contains both file names.
  - `test_invalid_yaml_names_file`, `test_missing_path`, `test_empty_directory`.
  - `test_error_str_format`: `str(PolicyError("p.yaml", "x", "bad"))` is exactly `"p.yaml: policy x: bad"`.
- [ ] **Step 2:** run `uv run pytest tests/policy -q`. Expected: it fails because `veto.policy.loader` doesn't exist.
- [ ] **Step 3:** implement `errors.py`, `models.py` and `loader.py`. Run the tests. Expected: they pass.
- [ ] **Step 4: commit** `feat: load and validate policy files`.
- [ ] **Step 5: write failing tests** in `tests/policy/test_version.py`:
  - `test_version_format`, which matches `^sha256:[0-9a-f]{12}$`
  - `test_version_stable_across_loads`
  - `test_version_changes_when_bytes_change`, where adding one space changes the hash
  - `test_version_changes_when_file_renamed`
  - `test_version_matches_reference`, which computes the expected value in the test with `hashlib`, using the exact recipe from Global Constraints
- [ ] **Step 6:** implement the hash in `loader.py`. Run `uv run pytest tests/policy -q && uv run mypy`. Expected: pass and `Success`.
- [ ] **Step 7: commit** `feat: hash loaded policy files into a policy version`.

### Task 2 (Lane B): CEL adapter

**Files:**
- Create: `src/veto/engine/cel.py`
- Test: `tests/engine/test_cel_adapter.py` (adapter behavior), `tests/engine/test_cel_behavior.py` (library facts the engine relies on)

**Interfaces (produced):**
```python
class CelCompileError(Exception): ...      # message is human readable, no C++ noise beyond the CEL error text
class CelEvalError(Exception): ...         # message: the CEL error text, or "expected bool, got <TYPE>"

class CompiledExpr:                        # opaque wrapper; holds the cel Expression
    source: str

def new_env() -> CelEnv                    # variables per spec 8.1: call, run (map string->dyn), history, attempts (list of that map), now (timestamp)
def compile_bool(env: CelEnv, source: str) -> CompiledExpr   # CelCompileError on parse/check error, or return type not BOOL/DYN
def make_activation(env: CelEnv, data: Mapping[str, Any]) -> CelActivation   # wraps env.Activation; conversion failures raise CelEvalError
def eval_bool(expr: CompiledExpr, activation: CelActivation) -> bool         # raised exception, ERROR value, or non-BOOL result all become CelEvalError
```
`CelEnv` and `CelActivation` are type aliases (`Any` is acceptable, since the library has no stubs for mypy), declared in `cel.py`.

- [ ] **Step 1: write failing behavior tests** in `tests/engine/test_cel_behavior.py`, through the adapter, each with a docstring stating the fact:
  - `test_int_and_double_compare_natively`: `call.args.amount > 500.0` gives False for 500 and 500.0, True for 501.
  - `test_missing_key_is_eval_error`: the CelEvalError message contains `Key not found`.
  - `test_has_guards_missing_key`: `has(call.args.amount)` gives False on `{}`.
  - `test_exists_over_history`: `history.exists(h, h.tool == "lookup_order")`.
  - `test_filter_size_and_map_equality`: `attempts.filter(a, a.args == call.args).size() >= 2` with two equal dicts.
  - `test_datetime_becomes_timestamp`: aware UTC datetimes. `now - h.at < duration("60s")` is True at 30 s apart and False at 90 s apart.
  - `test_ends_with_on_dyn_string`.
  - `test_type_mismatch_is_eval_error`: `call.args.amount > 500.0` with `amount: "x"`.
  - `test_huge_int_is_eval_error`: `amount: 10**30` raises CelEvalError from `make_activation` or `eval_bool`, never another exception type.
  - `test_nested_args_are_reachable`: `call.args.items[0].sku == "A"`.
- [ ] **Step 2: write failing adapter tests** in `tests/engine/test_cel_adapter.py`:
  - `test_compile_rejects_syntax_error`
  - `test_compile_rejects_non_bool_return`: `"1 + 1"` raises CelCompileError and the message mentions bool
  - `test_compile_accepts_dyn`: `call.args.flag`
  - `test_eval_non_bool_dyn_result`: `call.args.flag` with flag `"yes"` raises CelEvalError("expected bool, got STRING")
  - `test_unknown_variable_rejected_at_compile`: `foo == 1`
- [ ] **Step 3:** run `uv run pytest tests/engine -q`. Expected: it fails because `veto.engine.cel` doesn't exist.
- [ ] **Step 4:** implement `cel.py`. Run the tests and `uv run mypy`. Expected: pass and `Success`. If any behavior test shows the library differs from the "Probe results" above, change the test to match the real behavior, and put the difference in the lane report (the orchestrator records it in DECISIONS).
- [ ] **Step 5: commits**, in order:
  - `test: pin cel-expr-python behaviors the engine relies on` (behavior tests plus the minimal adapter needed to run them)
  - `feat: add CEL compile and evaluate adapter` (the rest)

---

### Task 3: Engine evaluate (after both lanes land)

**Files:**
- Create: `src/veto/engine/types.py` (the dataclasses from spec section 11, verbatim field names, frozen and slotted), `src/veto/engine/engine.py`, `policies/starter.yaml` (spec 8.2 verbatim; delete `policies/.gitkeep`)
- Modify: `src/veto/engine/__init__.py` (re-export `Engine` and the types)
- Test: `tests/engine/test_engine.py`, `tests/engine/test_starter_policies.py`

**Interfaces:**
- Consumes: `PolicySet` and `PolicyError` from Task 1, and `new_env`, `compile_bool`, `make_activation`, `eval_bool`, `CelCompileError`, `CelEvalError` from Task 2.
- Produces:
```python
class Engine:
    @classmethod
    def from_policy_set(cls, ps: PolicySet, *, slow_eval_warn_ms: float = 50.0) -> Engine
        # compiles every policy; CelCompileError -> PolicyError(policy.source, policy.id, "invalid violation expression: <msg>")
    policy_version: str        # property, == ps.version
    policies: tuple[Policy, ...]
    def evaluate(self, c: Call, st: RunState, now: datetime) -> Decision
```
- The activation data uses exactly the spec 8.1 shapes. `run` is `{"started_at": st.started_at, "call_count": len(st.attempts)}`, and `call` is `{"tool", "args", "agent_id", "run_id"}`.
- Evaluation order follows `policies` order, and violations come out in that order. If an applicable policy raises `CelEvalError`, an `on_error="violate"` policy gives `Violation(..., error=True)` and an `"ignore"` policy is skipped. If building the activation fails, every applicable policy is treated as having errored.
- Any other exception from a policy is handled the same as `CelEvalError`, and logged once at ERROR level with the policy id. `evaluate` never raises.
- An evaluation slower than `slow_eval_warn_ms` logs a WARNING on logger `veto.engine` with `extra={"policy_id": ..., "duration_ms": ...}`.

- [ ] **Step 1: write failing tests** in `tests/engine/test_starter_policies.py`. The fixture is `Engine.from_policy_set(load_policies("policies/starter.yaml"))`. One parametrized table with ids:
  - lookup then refund 42.5 on the same order: allow
  - refund with no lookup: block, `refund-requires-order-lookup`
  - lookup A-1 then refund A-2: block
  - lookup that failed (status `failed`) then refund: block
  - refund 750 after a lookup: block, with both `refund-amount-cap` and `refund-large-needs-approval` violations in that order
  - refund 250: require_approval
  - refund exactly 100.0: allow
  - refund exactly 500.0: require_approval
  - refund with no amount: block, `refund-amount-cap`
  - email to `jane@example.com`: allow
  - email to `x@gmail.com`: block
  - email to `jane@support.example.com`: block (the policy as written)
  - email with no `to`: block
  - lookup with two identical earlier attempts: block, `repeat-call-loop`
  - one identical earlier attempt: allow
  - a different-args earlier attempt: allow
  - a blocked earlier attempt still counts toward `repeat-call-loop`
- [ ] **Step 2:** add `test_int_and_float_amounts_decide_the_same` (Review Focus 1), for amounts 100/100.0, 500/500.0 and 501/501.0.
- [ ] **Step 3:** write failing tests in `tests/engine/test_engine.py`:
  - `test_no_applicable_policies_allows`
  - `test_wildcard_applies_to_any_tool`
  - `test_block_beats_approval`
  - `test_warn_never_changes_decision`: a warn violation is reported and the decision stays allow
  - `test_eval_error_violates_by_default`: `error=True`
  - `test_on_error_ignore_skips_only_that_policy` (Review Focus 4)
  - `test_huge_int_arg_fails_closed` (Review Focus 3)
  - `test_compile_error_names_file_and_policy`
  - `test_policy_version_exposed`
  - `test_slow_eval_logs_warning`: `slow_eval_warn_ms=0.0`, assert with `caplog` that the record has `policy_id`
  - `test_run_call_count_and_now_visible`: policies on `run.call_count >= 2` and `now - run.started_at > duration("1h")`
- [ ] **Step 4:** run `uv run pytest tests/engine -q`. Expected: it fails, because `Engine` doesn't exist yet.
- [ ] **Step 5:** implement `types.py`, `engine.py` and `starter.yaml`. Run `uv run pytest -q && uv run mypy`. Expected: all pass and `Success`.
- [ ] **Step 6: commits**:
  - `feat: add engine call, run state and decision types`
  - `feat: add starter policies`
  - `feat: evaluate calls against compiled policies`
  - `test: cover starter policies with allow and violation cases`

### Task 4: Property test and benchmark baseline

**Files:** create `tests/engine/test_engine_properties.py`, `tests/bench/test_engine_bench.py`, `tests/conftest.py` (hypothesis profiles: `default` with `max_examples=2000` and `deadline=None`, `long` with `max_examples=20000`, loaded from the env `HYPOTHESIS_PROFILE`).

- [ ] `test_evaluate_never_raises`:
  - Strategy: recursive JSON values (None, bool, ints including outside int64, floats including nan and inf, text, lists, string-keyed dicts) for `args` and `result`, and lists of up to 20 `HistoryEntry` and `Attempt` with random statuses, decisions and tz-aware datetimes.
  - Engine: the starter policies plus one `"*"` warn policy reading `call.args.x.y`.
  - Asserts the result is a `Decision` whose `decision` is in the three values.
- [ ] Benchmark: `test_bench_evaluate[history=0|100]` on the starter set. It stays skipped in `make test`. `make bench` runs it. Run it once and keep the output in the PR description only. Per the spec, no numbers go into the docs yet.
- [ ] Run `uv run pytest -q`. Expected: pass, with the benchmarks skipped.
- [ ] **Commits:**
  - `test: prove evaluate never raises on arbitrary JSON`
  - `perf: add engine benchmark baseline`

### Task 5: `veto validate`

**Files:** modify `src/veto/cli.py`, `Makefile` (`validate: uv run veto validate --policies ./policies`) and `.github/workflows/ci.yml` (add `make validate`). Tests go in `tests/test_cli_validate.py`.

- [ ] Write failing tests:
  - `test_validate_starter_ok`: exit 0, and stdout matches `^ok: 5 policies, sha256:[0-9a-f]{12}$`
  - `test_validate_invalid_file_exits_2`: stderr contains the file name and the policy id
  - `test_validate_bad_cel_exits_2`: stderr contains `invalid violation expression`
  - `test_validate_uses_veto_policies_env`
  - Update `test_unbuilt_commands_return_2` so it covers only `test`.
- [ ] Implement it: `--policies` defaults to `os.environ.get("VETO_POLICIES") or "./policies"`. Run `make lint typecheck test validate`. Expected: all green, and `ok: 5 policies, sha256:...`.
- [ ] **Commit:** `feat: add veto validate command`

### Wrap-up

- [ ] Orchestrator: add DECISIONS entries from the lane B findings: D-011 (CEL compares ints and doubles natively, so numbers are not normalized) and D-012 (missing keys come back as ERROR values). Commit: `docs: record CEL behavior decisions`.
- [ ] Roadmap steps 4 to 7: verify, run the whole-branch review, update PROGRESS.md, write the summary.
