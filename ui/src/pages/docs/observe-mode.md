---
layout: ../../layouts/Doc.astro
title: Observe first
description: Run Veto without stopping anything, and see what it would have blocked.
---

Not ready to block anything? Start the server with `VETO_MODE=observe`. Every call runs, Veto records what the rules would have decided, and nothing is blocked or held:

```bash
VETO_MODE=observe uv run veto serve
```

`POST /v1/check` then answers `allow` with the same `violations` and `"observed": "block"` (or `"require_approval"`). The SDK logs "issue_refund would have been blocked (observe mode): ..." and runs the tool. No approval is created and no webhook fires. Later rules see an observed call as having run, because it did. Switch to the default `VETO_MODE=enforce` when the log looks right.
