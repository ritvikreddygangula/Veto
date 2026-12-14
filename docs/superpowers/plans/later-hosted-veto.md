# Later: hosted Veto (not now)

Decided 2026-12-14: skip in the adoption work, do it as the next major change after phase 5.

**What it is:** Veto run for you. Sign up, get an API key, point `Veto("https://...", api_key=...)` at it, use the dashboard, run nothing yourself.

**Needs its own spec before a plan.** Known pieces:
- Tenants: a `tenant_id` on every table and every store query, enforced in the store layer (adoption rule 4 keeps this possible).
- Accounts, API keys (per tenant, rotatable), the dashboard login that replaces the single admin token.
- Per-tenant limits and rate limiting; usage metering.
- Operations: Postgres backups, region, uptime monitoring, incident process.
- Data: retention and redaction per tenant, export and delete on request.
- Billing and a pricing page.
- Security review before any customer data is accepted (arguments are stored as sent today).

**Not decided:** pricing, hosting provider, whether free tier exists, whether self-host stays feature-equal.
