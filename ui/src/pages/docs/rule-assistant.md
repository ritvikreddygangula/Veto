---
layout: ../../layouts/Doc.astro
title: Rules that help you write rules
description: Draft a rule from a plain sentence, check it against real calls, and find the gaps in the ones you have.
---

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
