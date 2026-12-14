---
layout: ../../layouts/Doc.astro
title: Deploying
description: Docker, Postgres, the environment variables, and what to keep private.
---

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

MIT licensed. Design notes: [docs/DECISIONS.md](https://github.com/ritvikreddygangula/Veto/blob/main/docs/DECISIONS.md).
