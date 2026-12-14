# Veto dashboard: design direction

Written with the awwwards method, scaled to an admin tool: no loader, no WebGL. The craft goes into type, layout, one signature motion, states and accessibility.

## Brief
Subject: Veto, a policy check that holds, blocks or allows an AI agent's tool calls. Audience: the person on call who decides held calls (a support lead, an ops engineer). Job: decide fast, with context, and see afterwards what happened and why. Stack: static HTML, CSS and vanilla JS inside the Python wheel, served under `default-src 'self'` (the skill's Next.js default is out: no build step, no CDN, fonts bundled).

## Concept (three considered, one chosen)
1. **The Docket** (chosen): every held call is a case file waiting for a verdict. "Veto" is Latin for "I forbid": a ruling. Metaphor: a court clerk's docket, case cards, a rubber stamp. Anchor: the product's only human act is a verdict.
2. Interlocking tower: calls as trains on a track, decisions as signals. Rejected: diagrammatic, hard to read a list in.
3. Black-box recorder: a flight-data timeline. Rejected: fits Calls, not the decide-now job.

Concept card
- Idea: the dashboard is a docket; you rule on case files.
- Signature: the verdict stamp. Approve or Deny presses a stamp (APPROVED green, DENIED red) onto the case card, which then files away.
- Motion verb: stamp. Fast down, tiny rebound, settle. Everything else is quiet: 140 to 220 ms ease-out, no bounce.
- Emotion: calm and exact. Nothing shouts until a call needs a human.
- Screenshot frame: a case file with its amount in large serif and a half-pressed red DENIED across it.
- Idle: the status dot breathes at the poll interval (3 s cycle). Off under reduced motion.

## System
- Palette (roles): paper `#f2f3ef` ground, card `#fbfbf9`, ink `#15181c`, muted `#5c646c` (5.9:1 on paper), line `#d5d8d1`, allow `#0b6b46` (6.2:1), deny `#a3241b` (6.4:1), hold `#8f5500` (5.3:1), focus `#2447d1`. Verdict colours carry meaning only; nothing else is coloured.
- Type: Instrument Serif 400 for titles, counts and the amount on a case (display, tight). Geist 400 to 700 for interface text (14 to 15 px, 1.5). Geist Mono 400 to 600 for arguments, ids and stamps. All bundled as woff2 (OFL), `font-display: swap`.
- Scale: 12, 13, 14, 15, 18, 24, 32, 44 (display), fluid only on the page title.
- Space: 4, 8, 12, 16, 24, 32, 48. One radius: 3 px (paper is sharp). One border: 1 px line.
- Layout: 232 px rail + a main column capped at 960 px. Held cards on a 12-column grid: case (8) and history (4); stacked below 900 px. Phone: rail becomes a top bar and a bottom tab bar, 44 px targets.
- Motion language: `ease-out cubic-bezier(.2,.8,.2,1)`; stamp `cubic-bezier(.2,.9,.25,1.25)` 180 ms; filing away 260 ms. Reduced motion: no animation, the stamp shows 450 ms and the card goes.
- Voice: plain and short. "Nothing is waiting for you." Never "oops".

## Genericness test
A default dashboard is a dark sidebar, cards with big KPI numbers and a purple accent. This one is paper, serif and a stamp, has no KPI row, and the only colours are verdicts. Changed after the first sketch: removed a stats strip at the top of Held; the history panel does that job in context.
