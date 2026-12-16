---
layout: ../../layouts/Doc.astro
title: Rule suggestions
description: Veto proposes a rule change from how your admins decide, and can activate the safe ones itself.
---

When admins keep approving the same kind of call, Veto can propose the rule change instead of making you write it. It never changes a rule on its own.

```bash
veto auto set issue_refund --mode suggest   # every tool starts in manual
# approve held calls as a category, not just once
veto approvals approve CALL --scope category --max amount=250 --equals category=damaged
# after three decisions that agree
veto suggestions generate --traces mine.jsonl   # your labeled calls (quickstart, last step)
veto suggestions show 01M9P3XWA4A7ZVRXJD3BQCX9D2
veto suggestions shadow 01M9P3XWA4A7ZVRXJD3BQCX9D2
# ... let calls through ...
veto suggestions accept 01M9P3XWA4A7ZVRXJD3BQCX9D2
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

**Switch it on first:** every tool is `manual` by default, so nothing is proposed until you run `veto auto set issue_refund --mode suggest` (see "Automatic activation").

A suggestion is a change to one rule. A rule that held the calls becomes "held, unless the call is inside the scope the admins approved": their lowest ceiling, their `arg_equals` values, and the trusted facts every one of them carried. Denials make a new durable hold instead. It proposes only after `--min-agree` decisions (default 3) that agree, and it says why it stays silent when decisions conflict, overlap an opposite decision, carry different facts, or name no scope. It never touches a locked rule or a block rule.

`generate` runs on your machine because it needs your traces. Before a suggestion is stored it must compile, change one rule, keep every trace label the live rules got right, change decisions only inside the scope, keep the admins' own decisions, and leave every boundary case around them unchanged (just over the limit, 0, -1, another category, a missing fact, the same call twice). A suggestion that fails prints which check and why, and is not stored.

`accept` is refused until the suggestion has met real traffic: `shadow` loads it as the shadow candidate, and at least `VETO_SUGGEST_MIN_SHADOW` checks (default 20) must have run with every disagreement inside the scope and in the intended direction. It is also refused when the active rules moved since it was made (`stale_suggestion`; run `generate` again), and a locked rule is refused again at accept. Then it publishes through rule versions, so `veto policies rollback` undoes it. There is no way to skip the shadow run; publish by hand if you must.

`veto suggestions generate --llm` also reads the reason of `suggest` decisions that have no conditions (`VETO_ASSIST_LLM_URL`, `VETO_ASSIST_LLM_MODEL`, `VETO_ASSIST_LLM_KEY`). The model sees the sentence and the argument names and kinds, never their values, and can only name fields and values the approved call actually has; everything else is refused. It writes no rule. A stored decision is replayed without the history it had, so a rule about earlier calls (the starter's lookup rule) blocks it before and after; the suggestion's own decisions are judged on the rule being changed.

## Automatic activation

Each tool has a mode. `manual` (the default) keeps feedback and proposes nothing. `suggest` proposes and waits for a person (above). `bounded` lets a tested suggestion turn on by itself, inside limits you write, and take itself back if the tool starts to misbehave.

```bash
veto auto set issue_refund --mode bounded \
    --equals category=damaged,defective --ceiling amount=300 \
    --min-feedback 5 --min-checks 50 --min-shadow-minutes 60 --watch-minutes 120
veto auto run --dry-run      # what would happen, and why anything waits
veto auto activations        # what was activated by itself, and how it went
```

A suggestion activates by itself only when all of these hold: it narrows a rule (a new `hold` rule always waits for you); its scope pins every `--equals` argument to an allowed value and caps every `--ceiling` argument at or below the limit (a scope that says nothing about a limited argument is outside); it rests on `--min-feedback` agreeing decisions; its shadow run has `--min-checks` checks, no unexpected disagreement, and began `--min-shadow-minutes` ago; and no earlier automatic change to that tool is still being watched. Locked rules are never touched. Anything outside waits for you, exactly as in `suggest` mode.

For `--watch-minutes` afterwards Veto compares the tool's calls with the window before. If the share of failed results goes above `--max-error-rate` (default 0.2), or the decision mix moves more than `--max-mix-shift` (default 0.3), it activates the previous version again, sets the tool back to `suggest` and stops. It never overwrites a change a person made in the meantime. A tool with too few calls (`--min-watch-calls`, default 20) is recorded as confirmed but not judged. Set `VETO_APPROVAL_WEBHOOK` to be told: you get `auto_activated` and `auto_rolled_back` events (tool, versions, reason, no call arguments). `veto serve` runs a pass every `VETO_AUTO_POLL` (default 30s, `0` turns it off); `veto auto run` runs one now.
