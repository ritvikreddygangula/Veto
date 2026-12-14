---
layout: ../../layouts/Doc.astro
title: Rule versions
description: Every change to the rules is a version you can compare, activate and roll back.
---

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
