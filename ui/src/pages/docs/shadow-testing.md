---
layout: ../../layouts/Doc.astro
title: Shadow testing
description: Try a rule change on live traffic without changing any answer.
---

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
