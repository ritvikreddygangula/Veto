---
layout: ../../layouts/Doc.astro
title: Trusted facts
description: Facts your backend knows, like who the user is, that a rule can rely on and the agent cannot forge.
---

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
