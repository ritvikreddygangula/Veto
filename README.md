# Veto

Veto checks an AI agent's tool calls before they run, against rules you write in [CEL](https://cel.dev). Each call gets `allow`, `block` or `require_approval`, with the rule that decided it. No LLM is involved, so the same call always gets the same answer.

Demo: **https://veto.ritvikreddy.dev**

```python
@run.guard
def issue_refund(order_id: str, amount: float) -> dict: ...


issue_refund("A-1001", 900.0)  # raises VetoBlocked: no lookup of A-1001 first, over the 500 cap
```

About 14 µs per check, and 488 of 488 labeled test calls decided correctly ([benchmarks](docs/BENCHMARKS.md), [eval log](docs/EVAL_LOG.md)).

## Quick start

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/). No clone.

```bash
mkdir my-agent && cd my-agent
uvx --from veto-server veto init      # rules in ./policies and an admin token in ./.env
uvx --from veto-server veto serve     # Veto on 127.0.0.1:8080
```

`veto init` prints the four lines to put in front of a tool in your agent (`pip install veto-guard`). To watch before you block anything, start the server with `VETO_MODE=observe` ([Observe first](#observe-first)).

## Try it from a clone

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/ritvikreddygangula/Veto.git && cd Veto
make install
make run                                      # Veto on 127.0.0.1:8080
uv run python examples/support_agent.py       # in a second terminal: allow, approval, block
```

To chat with a real model whose tools Veto guards (`/ticket` sends a prompt injection):

```bash
LLM_BASE_URL=http://localhost:11434/v1 make chat   # Ollama with qwen2.5:7b
```

## Rules

```yaml
version: 1
policies:
  - id: refund-requires-order-lookup
    tools: [issue_refund]
    effect: block                  # block, require_approval or warn
    violation: >-                  # true means the call breaks the rule
      !history.exists(h, h.tool == "lookup_order" && h.status == "succeeded" &&
        h.args.order_id == call.args.order_id)
    message: issue_refund called without a successful lookup_order for the same order_id.
    fix:                           # optional: what to tell the agent to do next
      tool: lookup_order           # a tool to call first, and/or ...
      hint: Look up this order first, then try the refund again.   # ... one line, up to 300 characters
```

`fix` is advice for the agent, not part of the rule's logic. It comes back with the violation in `/v1/check` and in the call's receipt, and `for_model()` in the SDK turns it into "Next step: call lookup_order. Look up this order first, then try the refund again." A blocked call with a fix tells the model to take that step and try again; a held call still says not to retry. Changing a `fix` changes the rules' version like any other edit. With the bundled starter rules, a local `qwen2.5:7b` agent recovered by calling `lookup_order` after its first blocked refund in 8 of 8 tries; with the same rules minus `fix` it never did (0 of 8).

Rules can use `call` (tool, args), `history` (earlier allowed calls and how they went), `attempts` (every earlier call, blocked ones too), `run` and `now`. Any matching `block` rule blocks; otherwise any `require_approval` rule holds the call. A rule that errors counts as matched.

`make validate` checks the rules. `make replay` runs them against labeled calls in `testdata/traces` and lists every wrong answer.

## Python SDK

```bash
pip install veto-guard
```

```python
from veto_guard import Veto, VetoBlocked, ApprovalRequired

run = Veto("http://127.0.0.1:8080", agent_id="support-bot").start_run()


@run.guard
def issue_refund(order_id: str, amount: float) -> dict: ...


try:
    issue_refund("A-1001", 42.5)
except (VetoBlocked, ApprovalRequired) as exc:
    tool_result = exc.for_model()  # what was stopped and why, for the model to tell the user
```

If Veto is down, guarded tools raise `VetoUnavailable` (or run unchecked with `fail_mode="open"`).

## Integrations

All of these live in `veto-guard`; every one has a runnable example in [examples/](examples/) that shows an allowed, a held and a blocked call against a local server.

| You use | Do this | Example |
|---|---|---|
| async tools | `@run.guard` on an `async def`, nothing else changes | |
| OpenAI or Anthropic tool loop | `run_tool_calls(run, response_tool_calls, tools)` returns the messages to send back; `arun_tool_calls` for async tools | [tool_loop.py](examples/tool_loop.py) |
| LangChain, LangGraph | `protect_tools(run, tools)` from `veto_guard.langchain` (`pip install veto-guard[langchain]`); LangGraph's `ToolNode` takes the same tools | [langchain_tools.py](examples/langchain_tools.py) |
| CrewAI | `protect_tools(run, tools)` from `veto_guard.crewai` (`pip install veto-guard[crewai]`) | [crewai_tools.py](examples/crewai_tools.py) |
| any MCP server | `veto-mcp-proxy --url http://127.0.0.1:8080 -- <server command>` | [mcp_proxy_demo.py](examples/mcp_proxy_demo.py) |

A blocked or held call comes back to the model as the tool result, in words it can pass on to the user ("Veto blocked the issue_refund call, so it did not run. Reason: ..."), and the agent carries on. LangChain and CrewAI take `raise_on_block=True` if you want the exception instead.

**MCP in Claude Desktop** (or any client with an `mcpServers` config): replace the server's command with the proxy.

```json
{"mcpServers": {"shop": {"command": "veto-mcp-proxy",
  "args": ["--url", "http://127.0.0.1:8080", "--", "npx", "your-mcp-server"]}}}
```

The proxy checks every `tools/call`, forwards the allowed ones, and answers a blocked or held one with an error result the model can read, so the real server never sees it. It fails closed: Veto unreachable, a batch, a repeated JSON key or a malformed `tools/call` is refused (`--fail-open` runs unreachable-Veto calls unchecked). A call is checked as it arrives, so a rule that needs an earlier call's outcome sees it once that call's answer has passed through; clients that wait for each answer (the usual case) are fine.

## Observe first

Not ready to block anything? Start the server with `VETO_MODE=observe`. Every call runs, Veto records what the rules would have decided, and nothing is blocked or held:

```bash
VETO_MODE=observe uv run veto serve
```

`POST /v1/check` then answers `allow` with the same `violations` and `"observed": "block"` (or `"require_approval"`). The SDK logs "issue_refund would have been blocked (observe mode): ..." and runs the tool. No approval is created and no webhook fires. Later rules see an observed call as having run, because it did. Switch to the default `VETO_MODE=enforce` when the log looks right.

## Dashboard

Open `http://127.0.0.1:8090/ui` (the server's own address) and sign in with a name and the `VETO_ADMIN_TOKEN` from `.env`. The token stays in that browser tab and is never put in a URL.

- **Held**: each call waiting for a person, with what that user did in the last 7 days ("3rd issue_refund from cust_maya"). That needs `context.user_id` sent from your backend with the context token. Approve, deny, or "Approve all like this".
- **Calls**: every check, filterable, with a receipt for each. In observe mode a call shows "would have been blocked".
- **Rules**: versions, a diff against the active one, activate or roll back.
- **Suggestions**: proposed rules, hints from decisions you repeat (shown, never applied), and the auto-activation settings.

The files are plain HTML, CSS and JavaScript inside the package: no build step, no CDN, and a CSP of `default-src 'self'`.

## Approvals

A rule with `effect: require_approval` holds the call until a person decides. Start the server with an admin token, then answer from a second terminal:

```bash
export VETO_ADMIN_TOKEN=pick-a-long-random-string
uv run veto serve &
uv run veto approvals list
uv run veto approvals approve call_01J... --scope this_call --reviewer dana --reason "damaged item"
uv run veto approvals deny call_01J... --scope this_call --reason "not damaged"
```

Every decision says what it means with `--scope`, and a bare yes or no is refused:

| `--scope` | Meaning |
|---|---|
| `this_call` | Just this call. Stored as feedback, marked not for learning. |
| `category` | Calls like this one. Needs `--max NAME=NUMBER`, `--equals NAME=VALUE` or `--agent ID` (repeat as needed), and the call must itself fit them. |
| `suggest` | Feedback for a later rule proposal. Changes no rule. |

```bash
uv run veto approvals approve call_01J... --scope category --max amount=500 --agent support-bot
uv run veto feedback list
```

```
01M9NWDGN022VE6ZG97Q5NJETC  approved  category  issue_refund  dana  damaged item
```

Each decision is kept as feedback, apart from run history, with the call's arguments, the rule version, the rules that held it, who decided, why and the scope. Set `VETO_FEEDBACK_REDACT=card.number,customer.email` (dotted paths into the arguments) to drop those keys before they are stored; the `reason` text is not scanned, so keep secrets out of it. Delete old feedback from cron with `veto feedback purge --older-than-days 90 --database-url ...` (or set `VETO_FEEDBACK_RETENTION_DAYS`). `GET /v1/feedback?tool=&scope=` needs the admin token.

Without `VETO_ADMIN_TOKEN` the approval endpoints answer 503 and nothing can be approved. An approval covers that one call and its arguments, nothing else: an identical second call is held again. Deciding a call twice, or one that was not held, is a 409.

To make the agent wait for the answer, guard the tool with a timeout in seconds:

```python
@run.guard(wait_for_approval=30)
def issue_refund(order_id: str, amount: float) -> dict: ...
```

If it is approved the tool runs. If it is denied, `VetoBlocked` is raised with the reviewer's reason. If nobody answers in time, `ApprovalRequired` is raised, and its `for_model()` says Veto is still waiting for a person.

Set `VETO_APPROVAL_WEBHOOK` to an http(s) URL to be told about each new held call. Veto POSTs JSON with the tool, its arguments, the reasons, and (if `VETO_PUBLIC_URL` is set) the approve endpoint. Arguments are included, so point it only at somewhere that may see them. It is sent after the check has answered, and a failure is logged, never raised. `make chat` waits for approval for `CHAT_APPROVAL_WAIT` seconds (default 120).

For MCP clients like Claude Desktop, see [mcp_demo/](mcp_demo/README.md).

## Rules that help you write rules

Three commands read your rules and your labeled calls, and suggest. They never change a rule on their own.

**Find rules that are dead, erroring or overruled.** The sample here is `testdata/fixtures/doctor/planted.yaml`, the starter plus four planted mistakes. Add `--database-url` to also read stored calls, which is the only way to spot a rule people always approve.

```
$ veto rules doctor --policies testdata/fixtures/doctor/planted.yaml --traces testdata/traces
[never_matched] refund-over-9000
  refund-over-9000 never fired in 120 calls (calls to issue_refund). Either nothing in this sample breaks it, or its condition can never be true.

[errors] email-subject-length
  email-subject-length hit an error in 3 calls of 132 it applies to (first: run loop-blocked-counts, step 1). ...
  fix:
    before: size(call.args.subject) > 200
    after:  !has(call.args.subject) || (size(call.args.subject) > 200)
    gate: ok, 0 decisions change

[overruled] refund-over-500
  refund-over-500 fired in 6 calls, and every time refund-amount-cap also fired with an equal or stronger effect, so it never changed a decision here.

no traffic: delete-account-needs-approval (no calls to its tools in this sample)

3 findings in 3 rules over 488 calls
```

**Ask what would fix the wrong answers.** `veto test --suggest` appends the smallest edit that fixes a group of misses without changing any other answer. This is the starter from before its refund gap was fixed (23 mismatches). Read the clause before you accept it: it comes from your traces.

```
$ veto test --policies testdata/fixtures/pre_gap_fix --traces testdata/traces --suggest
...
suggestions:
  [1] issue_refund: expected block, got allow (9 calls)
      change refund-amount-cap (widen):
        before: !has(call.args.amount) || call.args.amount > 500.0
        after:  (!has(call.args.amount) || call.args.amount > 500.0) || (has(call.args.amount) && call.args.amount <= 0)
      fixes 9 of 9; breaks nothing else; 14 wrong answers remain in all
```

**Draft a rule from a sentence.** Three templates (email domain allowlist, amount cap, amount needs approval). It prints the rule, its generated test cases as JSON lines, and the check against your traces, and writes nothing until you ask:

```
$ veto rules draft "only email addresses at our domain" --set domain=example.com
template: email_domain_allowlist
rule:
  - id: email-only-example-com
    ...
cases (13), as JSON lines:
{"run_id": "draft-1", "step": 1, "tool": "send_email", "args": {"to": "jane@example.com"}, "expect": "allow", "note": "an address at the domain"}
...
gate: own cases 13/13 pass, existing traces 488 steps, 0 decisions change
```

Add `--write-rule policies/starter.yaml` to append the rule (comments in the file are kept; a duplicate id or a failed check writes nothing) and `--write-cases FILE` to save the cases. A value the sentence does not contain is asked for: `add --set domain=example.com`. With `--llm` (set `VETO_ASSIST_LLM_URL`, `VETO_ASSIST_LLM_MODEL`, `VETO_ASSIST_LLM_KEY`) a model chooses the template and fills the values from your sentence. Only the sentence is sent; the rule is still built from the template and checked the same way.

## Rule versions

Every published rule set is stored whole and never edited. The server starts from `--policies`, publishes it as the first version, and from then on the stored active version is what decides. Change rules by publishing, not by editing files and restarting:

```bash
uv run veto policies list
uv run veto policies publish policies/ --author dana     # compiled here first, then on the server
uv run veto policies diff sha256:0d2415bf0382            # against the active version
uv run veto policies rollback sha256:0d2415bf0382
```

```
$ veto policies list
* sha256:e76243425d98  dana  2026-12-12T20:07:14.091053Z  1 rules
  sha256:0d2415bf0382  seed  2026-12-12T20:07:13.456116Z  6 rules
$ veto policies diff sha256:0d2415bf0382
removed  email-recipient-allowlist
removed  refund-amount-cap
...
added    no-delete
```

Publishing needs the admin token. A publish names the version it was based on (`--parent`, default: the active one), and a stale parent is a 409. A set that does not compile, is empty or repeats an id is refused and nothing changes. Each check reads the live rules once, so it decides and reports on one version (`policy_version` in the response). With several servers on one Postgres, the others follow within `VETO_POLICY_POLL` (default `3s`). A rule with `locked: true` may never be changed by an automated proposal; a human publish can, and `veto policies diff` marks it `[LOCKED]`.

## Trusted facts

Arguments come from the agent, so a rule can never trust them. For facts the agent must not be able to set ("the claim was verified"), your backend sends a separate `context` with the check, and rules read it as `context`:

```yaml
- id: refund-needs-verified-claim
  tools: [issue_refund]
  effect: require_approval
  violation: "call.args.amount > 100 && !(has(context.claim) && context.claim.verified == true)"
  message: the claim is not verified
```

```bash
export VETO_CONTEXT_TOKEN=a-different-long-random-string   # the backend holds it, the agent does not
curl -X POST localhost:8080/v1/check -H "X-Veto-Context-Token: $VETO_CONTEXT_TOKEN" \
  -d '{"run_id":"r1","tool":"issue_refund","args":{"amount":500},"context":{"claim":{"verified":true}}}'
```

`context` without the right `X-Veto-Context-Token` header, or on a server with no `VETO_CONTEXT_TOKEN`, is a `400 untrusted_context` and nothing is stored, so a fact is never silently dropped. A fact that is not there is a missing key like any other: the rule follows its `on_error` (default: it fires), so the rule above holds the call when no claim was sent. `verified: true` inside `args` changes nothing. The context is kept with the call, shown to admins on `GET /v1/approvals` and `GET /v1/feedback`, and never on `GET /v1/runs/{id}` or `GET /v1/calls/{id}`. Feedback copies it; list a path as `context.claim.ssn` in `VETO_FEEDBACK_REDACT` to drop it from that copy (other paths still mean arguments). Replay traces take an optional `"context"` object, so `veto test` can cover these rules. `VETO_CONTEXT_TOKEN` must differ from `VETO_ADMIN_TOKEN`. The Python SDK does not send context: it runs next to the agent, so send it from your backend.

## Shadow testing

Before you activate a rule change, run it next to the live rules on real traffic. Publish the new version without activating it (`veto policies publish` then `veto policies rollback <old>`, or publish and roll back), then:

```bash
uv run veto shadow set sha256:af0c3a8a94d8      # one candidate at a time; `veto shadow clear` stops
uv run veto shadow report
```

```
candidate sha256:af0c3a8a94d8 against active sha256:4019bbd939d6
6 checks, 2 disagreements
changes:
      2  require_approval -> allow
rules that fire on one side only:
      2  refund-held
newest:
  call_01M9P0RYE3WMQADY20PT4JXYNV  d3  issue_refund  require_approval -> allow
```

Every check is answered by the active rules first. After the answer is sent, the candidate is evaluated on the same run state and its decision is stored on the call; it never changes an answer, a status or a stored decision, and a failure in it is logged and dropped. A disagreement is a different decision (allow, require_approval, block). The report lists the rules that fired on one side only. `GET /v1/shadow` (admin) returns the same, `?version=` reports on an earlier candidate, and other servers on the same database follow the candidate within `VETO_POLICY_POLL`. Activating the candidate clears the slot. Shadowing costs one more evaluation and one small write per check.

To test a change against what admins decided and against boundary cases, replay them with `veto test`:

```bash
VETO_ADMIN_TOKEN=... uv run veto test --policies candidate/ --feedback \
    --counterexamples --baseline policies/
```

`--feedback` reads stored decisions from the server (`--url`, default `VETO_URL`) and adds one case per decision that is not `this_call`: approved must be allowed, denied must stay held. `--counterexamples` adds boundary cases around each approved decision, labeled with what the `--baseline` rules decide today: just over each limit, 0 and -1, far over the limit, another category, a missing trusted fact, and the same call twice. A candidate that changes one of them failed to stay inside what the admin approved: raising a threshold for everyone fails the other-category case. Failed or wrong-order lookups are not generated; write those as traces. The cases use the stored args, which have the `VETO_FEEDBACK_REDACT` keys removed, so a rule that reads a redacted key fails visibly.

## Rule suggestions

When admins keep approving the same kind of call, Veto can propose the rule change instead of making you write it. It never changes a rule on its own.

```bash
# approve held calls as a category, not just once
uv run veto approvals approve CALL --scope category --max amount=250 --equals category=damaged
# after three decisions that agree
uv run veto suggestions generate --traces testdata/traces
uv run veto suggestions show 01M9P3XWA4A7ZVRXJD3BQCX9D2
uv run veto suggestions shadow 01M9P3XWA4A7ZVRXJD3BQCX9D2
# ... let calls through ...
uv run veto suggestions accept 01M9P3XWA4A7ZVRXJD3BQCX9D2
```

```
- has(call.args.amount) && call.args.amount > 100.0
+ (has(call.args.amount) && call.args.amount > 100.0) && !(has(call.args.amount) && call.args.amount <= 250.0 && has(call.args.category) && call.args.category == "damaged" && has(context.claim) && has(context.claim.verified) && context.claim.verified == true)

scope: tool issue_refund; category = "damaged"; amount <= 250; claim.verified = true
reason: 3 agreeing decisions by dana: damaged in transit, verified
gates:
  passed  compiles  6 rules
  passed  one-rule  changes: refund-large-needs-approval
  passed  locked  no locked rule changes
  passed  traces  488 traces: only in-scope decisions changed
  passed  feedback  3 cases: the group's own now pass
  passed  counterexamples  24 cases unchanged
shadow: 31 checks, 8 disagreements, 0 unexpected
```

Suggestions are off until a tool is switched on: `veto auto set issue_refund --mode suggest` (every tool is `manual` by default, see "Automatic activation").

A suggestion is a change to one rule. A rule that held the calls becomes "held, unless the call is inside the scope the admins approved": their lowest ceiling, their `arg_equals` values, and the trusted facts every one of them carried. Denials make a new durable hold instead. It proposes only after `--min-agree` decisions (default 3) that agree, and it says why it stays silent when decisions conflict, overlap an opposite decision, carry different facts, or name no scope. It never touches a locked rule or a block rule.

`generate` runs on your machine because it needs your traces. Before a suggestion is stored it must compile, change one rule, keep every trace label the live rules got right, change decisions only inside the scope, keep the admins' own decisions, and leave every boundary case around them unchanged (just over the limit, 0, -1, another category, a missing fact, the same call twice). A suggestion that fails prints which check and why, and is not stored.

`accept` is refused until the suggestion has met real traffic: `shadow` loads it as the shadow candidate, and at least `VETO_SUGGEST_MIN_SHADOW` checks (default 20) must have run with every disagreement inside the scope and in the intended direction. It is also refused when the active rules moved since it was made (`stale_suggestion`; run `generate` again), and a locked rule is refused again at accept. Then it publishes through rule versions, so `veto policies rollback` undoes it. There is no way to skip the shadow run; publish by hand if you must.

`veto suggestions generate --llm` also reads the reason of `suggest` decisions that have no conditions (`VETO_ASSIST_LLM_URL`, `VETO_ASSIST_LLM_MODEL`, `VETO_ASSIST_LLM_KEY`). The model sees the sentence and the argument names and kinds, never their values, and can only name fields and values the approved call actually has; everything else is refused. It writes no rule. A stored decision is replayed without the history it had, so a rule about earlier calls (the starter's lookup rule) blocks it before and after; the suggestion's own decisions are judged on the rule being changed.

## Automatic activation

Each tool has a mode. `manual` (the default) keeps feedback and proposes nothing. `suggest` proposes and waits for a person (above). `bounded` lets a tested suggestion turn on by itself, inside limits you write, and take itself back if the tool starts to misbehave.

```bash
uv run veto auto set issue_refund --mode bounded \
    --equals category=damaged,defective --ceiling amount=300 \
    --min-feedback 5 --min-checks 50 --min-shadow-minutes 60 --watch-minutes 120
uv run veto auto run --dry-run      # what would happen, and why anything waits
uv run veto auto activations        # what was activated by itself, and how it went
```

A suggestion activates by itself only when all of these hold: it narrows a rule (a new `hold` rule always waits for you); its scope pins every `--equals` argument to an allowed value and caps every `--ceiling` argument at or below the limit (a scope that says nothing about a limited argument is outside); it rests on `--min-feedback` agreeing decisions; its shadow run has `--min-checks` checks, no unexpected disagreement, and began `--min-shadow-minutes` ago; and no earlier automatic change to that tool is still being watched. Locked rules are never touched. Anything outside waits for you, exactly as in `suggest` mode.

For `--watch-minutes` afterwards Veto compares the tool's calls with the window before. If the share of failed results goes above `--max-error-rate` (default 0.2), or the decision mix moves more than `--max-mix-shift` (default 0.3), it activates the previous version again, sets the tool back to `suggest` and stops. It never overwrites a change a person made in the meantime. A tool with too few calls (`--min-watch-calls`, default 20) is recorded as confirmed but not judged. Set `VETO_APPROVAL_WEBHOOK` to be told: you get `auto_activated` and `auto_rolled_back` events (tool, versions, reason, no call arguments). `veto serve` runs a pass every `VETO_AUTO_POLL` (default 30s, `0` turns it off); `veto auto run` runs one now.

## Deploying

```bash
make docker-build && make docker-run                                # Docker
uv run veto serve --store postgres --database-url postgresql://...  # keep runs in Postgres
```

| Endpoint | |
|---|---|
| `POST /v1/check` | Check a call; returns the decision, broken rules and a `call_id` |
| `POST /v1/calls/{call_id}/result` | Report how an allowed call went |
| `GET /v1/calls/{call_id}` | Where a call stands (`pending_approval`, `approved`, `denied`, ...), without its arguments |
| `GET /v1/runs/{run_id}` | Every call in a run |
| `GET /v1/policies` | Loaded rules |
| `GET /v1/approvals` | Admin: calls waiting for a decision, oldest first |
| `POST /v1/calls/{call_id}/approve`, `/deny` | Admin: decide a held call, with `{"reviewer", "reason"}` |

The admin endpoints need `Authorization: Bearer $VETO_ADMIN_TOKEN`. Everything else has no authentication, and arguments are stored as sent. Keep Veto on a private network.

MIT licensed. Design notes: [docs/DECISIONS.md](docs/DECISIONS.md).
