---
layout: ../../layouts/Doc.astro
title: Rules
description: A rule is a YAML entry with a CEL expression. This is every field it can have and everything an expression can read.
---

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

## Fields

| Field | Required | What it does |
|---|---|---|
| `id` | yes | Unique name, shown in every violation and receipt. |
| `description` | no | A line for people reading the file. |
| `tools` | yes | The tool names the rule applies to. |
| `effect` | yes | `block`, `require_approval` or `warn`. |
| `violation` | yes | A CEL expression. `true` means the call breaks the rule. |
| `message` | yes | What the agent and the reviewer are told when it does. |
| `on_error` | no | What a failing expression counts as. The default is a match. |
| `locked` | no | Keeps the rule out of automatic changes and suggestions. |
| `fix` | no | `tool` and/or `hint`: what the agent should do next. |

## What an expression can read

Rules can use `call` (tool, args), `history` (earlier allowed calls and how they went), `attempts` (every earlier call, blocked ones too), `run` and `now`. Any matching `block` rule blocks; otherwise any `require_approval` rule holds the call. A rule that errors counts as matched.

`make validate` checks the rules. `make replay` runs them against labeled calls in `testdata/traces` and lists every wrong answer.
