---
layout: ../../layouts/Doc.astro
title: Dashboard
description: Approve held calls, read every check, and roll back rules, in the browser.
---

Open `http://127.0.0.1:8080/ui` (the server's own address) and sign in with a name and the `VETO_ADMIN_TOKEN` from `.env`. The token stays in that browser tab and is never put in a URL.

- **Held**: each call waiting for a person, with what that user did in the last 7 days ("3rd issue_refund from cust_maya"). That needs `context.user_id` sent from your backend with the context token. Approve, deny, or "Approve all like this".
- **Calls**: every check, filterable, with a receipt for each. In observe mode a call shows "would have been blocked".
- **Rules**: versions, a diff against the active one, activate or roll back.
- **Suggestions**: proposed rules, hints from decisions you repeat (shown, never applied), and the auto-activation settings.

The files are plain HTML, CSS and JavaScript inside the package: no build step, no CDN, and a CSP of `default-src 'self'`.
