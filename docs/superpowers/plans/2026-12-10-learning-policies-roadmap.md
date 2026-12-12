# Learning policies from admin feedback: roadmap

> **For agentic workers:** this is the feature-level roadmap. Each feature gets its own detailed TDD plan (`docs/superpowers/plans/<date>-<branch>.md`, via superpowers:writing-plans) when its branch starts, because each design depends on what the previous branch settled. Execute with superpowers:subagent-driven-development or superpowers:executing-plans.

**Goal:** less work for the people who run Veto. Writing and fixing rules gets easier, and an admin's approve or deny decision becomes a tested, versioned rule change, so the same question isn't asked twice. No LLM is ever in the request path.

**Spec:** `future_plans.md` (repo root). Current state: `require_approval` leaves a call in `pending_approval` forever, the API has no auth, and rules load once at startup.

## Global constraints

- Every check is decided by CEL alone. Learners, LLMs and templates run in the background and only ever produce a proposal.
- A rule change never weakens a `block` rule to get a result. Approval rules are narrowed; block rules stay.
- The memory and Postgres stores behave the same. Every new store method gets a parity test.
- Fail closed: a missing approval, an unknown version or a broken candidate leaves the current behavior in place.
- One branch per feature, merged in order. `make lint typecheck test sdk-test` passes before every commit. No co-author trailers.
- Append to the PROGRESS.md log at the end of every branch (and every session): what was built, what was decided, what was checked, and your manual steps. Never delete old entries.

## Order, and why

| # | Feature | Branch | What the end user gets |
|---|---|---|---|
| 1 | Approvals that resolve | `feat/approvals` | A held call can be approved or denied, and the agent continues |
| 2 | Rule assistant | `feat/rule-assistant` | Write a rule in plain English, and get told which rules are broken, dead or missing, with a tested fix |
| 3 | Admin intent and feedback | `feat/approval-feedback` | Admins say "just this once" or "always for this kind of call", with a reason |
| 4 | Versioned rules | `feat/policy-versions` | Publish, see and roll back rule sets without a restart |
| 5 | Trusted facts | `feat/trusted-context` | Rules can use facts the agent can't fake, like "claim verified" |
| 6 | Shadow testing | `feat/shadow-eval` | Try a rule change on live traffic before it decides anything |
| 7 | Rule suggestions | `feat/rule-suggestions` | Veto proposes a tested rule change from repeated approvals; an admin turns it on |
| 8 | Bounded auto-activation | `feat/auto-promote` | Within limits the admin sets, safe suggestions turn on by themselves and roll back on trouble |

1 comes first because nothing else works while held calls are dead ends. 2 comes next because it needs nothing else and helps every user, including those who never use approvals; 7 reuses its check-and-test machinery. 4 comes before 7 because a suggestion is only useful when there's a safe way to switch it on and back off. 8 comes last because it's the only step that changes rules without a person.

---

## 1. Approvals that resolve (`feat/approvals`)

1. **Admin auth.** `VETO_ADMIN_TOKEN` (env) is required as a bearer token on every new admin endpoint. If it isn't set, admin endpoints return 503 and `/v1/check` is unchanged. Record it in `docs/DECISIONS.md`.
2. **Statuses.** Migration `002`: a pending call can become `approved` or `denied`, with reviewer, reason and time. Add the same in the memory store, plus a parity test.
3. **Endpoints.**
   - `GET /v1/approvals`: pending calls, oldest first.
   - `POST /v1/calls/{call_id}/approve` and `/deny`, with `{reviewer, reason}`.
   - Deciding twice, or deciding a call that isn't pending, returns 409.
4. **Bound to the exact call.** Approval covers that one `call_id` with its stored args, nothing else. An approved call joins `history` (it may now run) and reports its result as usual. Test: approving one 250 refund doesn't let a second 250 refund through.
5. **SDK resume.** `run.wait_for_approval(call_id, timeout=...)` polls until approved, denied or timed out. `@run.guard(wait_for_approval=30)` makes this automatic: the tool runs if approved and raises `VetoBlocked` if denied. `for_model()` says "waiting for a person" while it waits.
6. **Notification.** Optional `VETO_APPROVAL_WEBHOOK`: POST a short JSON message (tool, args, reasons, approve link) for each new pending call, sent after the check returns so it never slows a check.
7. **CLI.** `veto approvals list|approve|deny` for admins without a UI.
8. **Demo.** `make chat` shows "waiting for approval" and continues when you run `veto approvals approve <id>` in another terminal.

**Done when:** a held refund is approved from the CLI and the chatbot finishes the refund, and a denied one ends with the model telling the user why.

## 2. Rule assistant (`feat/rule-assistant`)

Writing CEL is the biggest hassle for a new user. This feature makes Veto help with it. Every suggestion is checked the same way before it's shown: it compiles, `make replay` still passes, and its expected decisions are listed.

1. **Shared gate.** `veto.assist.gate(candidate_policies, traces) -> GateReport`: compile, replay, and which decisions change and why. Features 6 and 7 reuse it.
2. **Rule health: `veto rules doctor`.** Read the stored calls and report:
   - rules that never matched
   - rules that error at runtime (and so fail closed)
   - rules that are always overruled by another rule
   - `require_approval` rules that admins nearly always approve (needs feature 1)

   Each finding comes with a plain-English explanation and, where a template fits, a fixed rule that passed the gate.
3. **Fixes from test misses: `veto test --suggest`.** For each wrong answer in a replay, propose the smallest change to one rule that fixes it without breaking the others, or say that none was found.
4. **Draft from plain English: `veto rules draft "only email addresses at our domain"`.** It prints a YAML rule plus generated test cases (allowed, blocked, edge). It works from templates first. An optional LLM, off by default, fills in template fields or, if no template fits, writes CEL that must pass the gate. Nothing is written to your rules until you accept it.
5. **Rule:** the assistant only suggests. It never edits rules on its own (that is feature 8, with limits).

**Done when:** `doctor` finds a planted dead rule and a planted erroring rule, `test --suggest`, run on the rules from before the gap-probe fix in `docs/EVAL_LOG.md`, finds a fix for at least one of the three probes, and `draft` produces the starter email rule from one sentence, with its tests passing.

## 3. Admin intent and feedback (`feat/approval-feedback`)

1. **Intent on every decision.** The approve and deny bodies require `scope`: `this_call`, `category` (with conditions such as tool, an amount ceiling or an agent), or `suggest`. A bare yes or no isn't accepted.
2. **Feedback table.** Migration `003`, kept across runs and separate from run history. Each row stores the call, its args, the rule version, the violations, the reviewer, the reason, the scope and the time.
3. **Redaction.** `VETO_FEEDBACK_REDACT`: arg paths that are dropped before storing. Retention days are configurable, and a nightly purge runs from the CLI.
4. **Read it.** `GET /v1/feedback?tool=&scope=` (admin only), and `veto feedback list`.
5. **Rule:** a tool that ran successfully is never counted as approval. Only an admin decision is feedback.

**Done when:** each scope round-trips through both stores, redacted fields never reach storage, and `this_call` rows are marked as not for learning.

## 4. Versioned rules (`feat/policy-versions`)

1. **Immutable versions.** Each published rule set is stored whole, with its hash, author, time and parent version. Nothing is edited in place.
2. **Atomic publish.** `POST /v1/policies` (admin): compile everything first, then swap the engine in one step. A check never sees half a rule set. A publish based on a stale parent gets 409.
3. **Rollback.** `POST /v1/policies/{version}/activate` reactivates any earlier version. `veto policies list|diff|publish|rollback` does the same from the CLI.
4. **Hot reload with several servers.** With Postgres, other servers pick up the active version within a few seconds, either polling or through LISTEN/NOTIFY. The check response already carries `policy_version`.
5. **Locked rules.** `locked: true` on a rule means a learner may never change or remove it. Only a human publish can, and the diff shows it.

**Done when:** publish, check, roll back and check again give the expected decisions with no restart, on both stores.

## 5. Trusted facts (`feat/trusted-context`)

1. **A separate input.** `/v1/check` accepts `context`, but only with a `VETO_CONTEXT_TOKEN` header that your backend holds and the agent doesn't. Without it, `context` is refused with 400 rather than ignored.
2. **In CEL.** Rules read `context` (for example `context.claim.verified`). Args set by the agent are never trusted.
3. **Stored with the call** so replays and feedback see the same facts.

**Done when:** a rule on `context.claim.verified` holds the call when the agent puts `verified: true` in its own args, and allows it when the backend supplies it.

## 6. Shadow testing (`feat/shadow-eval`)

1. **Candidate slot.** An admin can load a candidate version that is evaluated next to the active one on every check, after the active decision is made. It never changes the answer and adds no latency to it.
2. **Disagreement log.** Each case where the candidate and active versions disagree is recorded and shown at `GET /v1/shadow` and `veto shadow report`, with counts per rule.
3. **Replay from feedback.** `veto test --feedback` turns stored admin decisions into labeled cases, and `--counterexamples` adds the boundary cases a change has to keep holding: just over the new limit, missing trusted fact, other category, failed lookup, amount ≤ 0, over the hard cap, repeated call.

**Done when:** a candidate with a raised approval threshold shows exactly the expected disagreements on replayed traffic, and nothing else.

## 7. Rule suggestions (`feat/rule-suggestions`)

1. **Templates, not free-form rewriting.** Start with two templates:
   - narrow an approval rule for a scope (tool, amount ceiling, trusted fact)
   - add a hold for a tool and condition that admins keep denying

   A suggestion is a diff to one rule, never the whole set.
2. **From feedback.** Group `category` and `suggest` feedback by tool and scope. After N agreeing decisions, which you configure, fill in a template. Conflicting decisions mean no suggestion.
3. **Optional LLM, off by default.** It only reads the admin's free-text reason into template fields, with structured output that is validated. It never writes CEL, and it isn't involved in checks.
4. **Gate every suggestion:**
   - it compiles
   - the existing traces don't change, apart from the intended cases
   - the feedback and counterexample cases pass (feature 6), using the gate from feature 2
   - a shadow run is clean
   - locked rules are untouched (feature 4)
5. **Review.** `veto suggestions list|show|accept|reject`. `show` prints the diff, the reason, the feedback behind it and the expected decision changes. `accept` publishes through feature 4.

**Done when:** the damaged-item example in `future_plans.md` goes from feedback to an accepted, tested version, and every counterexample still holds.

## 8. Bounded auto-activation (`feat/auto-promote`)

1. **Modes:** `manual` (the default), `suggest` and `bounded`, set per tool.
2. **Limits the admin writes down:** tools, categories, an amount ceiling and the minimum amount of evidence (agreeing decisions plus shadow-run duration). Anything outside them falls back to `suggest`.
3. **Activation record:** both versions, the diff, the evidence, the gate results and the authority (`auto` and the limit that allowed it).
4. **Watch and roll back:** after an automatic activation, if the decision mix or error rate moves past set thresholds within a window, roll back automatically and notify through the feature 1 webhook.

**Done when:** a suggestion inside the limits activates automatically, one outside them waits for an admin, and a forced spike in errors rolls it back.

---

## Review focus (across features)

- An approval replayed or used twice by mistake: it has to stay bound to one call id (1).
- Two admins deciding the same call at once: one gets 409 (1, both stores).
- A publish while checks are in flight: each check sees the old set or the new one, never a mix (4).
- An agent sending its own `context`: refused, not trusted (5).
- A drafted or suggested rule that compiles but is wrong: it must fail the gate on its own generated cases and the existing traces before anyone sees it (2).
- Suggestions built from approvals alone: they must still pass counterexamples the admins never saw (7).
