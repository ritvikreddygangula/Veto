# Veto product page: design

## Brief

- **Subject:** Veto, a service that checks every tool call an AI agent makes before it runs.
- **Audience:** engineers building agents, and people hiring them.
- **Job:** understand it in under a minute, believe it, know how to set it up.
- **Not here:** a live server (Veto has no login), logos, testimonials, invented numbers.

## Concept card

```
Idea:        Every call your agent makes travels to an orange line. Veto is the line.
Metaphor:    A tribune stepping in front of an act and saying "veto", Latin for "I forbid".
Signature:   Calls run at the line: they cross it, wait on it, or stop dead against it.
Emotion:     A calm, firm hand. Nothing gets past by accident.
Motion verb: Travel, then cross or stop dead. A stopped call squashes against the line.
Screenshot:  The hero's run: five calls, one line, each one's answer is where it ended up.
```

Position is the answer. Left of the line is blocked, on it is waiting for a person, right of it
is allowed. The word beside each row says the same thing, for anyone who doesn't read the picture.

## System

- **Palette:** white ground, cool greys for panels, one deep navy for text and dark bands, and
  the line's orange as the only warm color.

  | Role | Value | Use |
  |---|---|---|
  | `bg` | `#ffffff` | the page |
  | `panel`, `panel-2`, `hair` | `#f4f5f8`, `#eaecf2`, `#e1e4eb` | the real world's side of a strip, cards, hairlines |
  | `ink`, `ink-2`, `soft` | `#0c1226`, `#1d2747`, `#586075` | text; a blocked or waiting call is an `ink` chip |
  | `night` (+ `-2`, `-hair`, `-text`, `-soft`) | `#0c1226` … | the How it works steps, Rules, code blocks |
  | `line` | `#ff4d2e` | the line, and nothing that competes with it |
  | `line-ink` | `#c2321a` | the word "Blocked", where orange text would fail contrast |

  History, 2026-12-05, at the owner's request: pink against dark green felt loud; two greys had
  no color; then periwinkle and ultramarine halves. The product-page rebuild settled on a white
  page with the line as the one color, like the product pages it took its structure from.
- **Type:**
  - Newsreader (SIL OFL, variable, optical sizes) for headings, the brand and big numbers. It replaced Zodiak:
    Zodiak's license forbids putting the font files in a public repository.
  - Archivo for text.
  - Martian Mono for calls, code and small labels.
  - Each has a fallback face tuned to its measurements so the page does not move when it loads.
- **Shape:** soft corners, scaled to size: 6px for chips, 10 to 14px for cards inside cards, 22px for
  panels and sections, pills for buttons and tabs. Nothing is square. Changed 2026-12-16, at the
  owner's request; the page was square before.
- **Nav:** one glass island floating at the top (brand, links, theme, Set it up). A pill slides
  under the link you point at with a soft spring, and rests on the section you are reading. The
  integration tabs use the same pill as a small segmented control.
- **Motion:** GSAP. A call travels in with `power3.in`, then crosses with `power3.out`, waits
  on the line, or squashes against it and settles. Everything runs only while on screen, and
  nothing moves under reduced motion; the static page shows a finished run.

## Layout

```
Home    hero        headline, one sentence, two actions, pip install | a live run of five calls
        facts       a slow marquee of plain facts
        how         three steps on navy | one call at a time goes to the line, the rule that
                    decides lights up on it, the answer comes back
        try it      the calls you can make | the answer, and your run as rows
        can do      six cards, each a drawn picture of the real thing first, then a title and a line
        learns      three frames: three approvals, the rule Veto offers, the next call needs nobody
        rules       on navy: six rules in plain words | the YAML Veto reads
        proof       23 unsafe calls got past, a bar; then 0, counting down; three measured numbers
        close       "Veto" with the line through it, what the word means, the two actions
        contact     one card per way to reach the maker (email, X, GitHub, portfolio), from `contact` in site.ts
Set up              sticky step index | the steps
404                 one row: this address, blocked
```

Rows show only the argument that decides the answer (`issue_refund(250)`), so a call fits on
its side of the line. The answer box and the cards show the whole call.

## Decisions

- **No loader, no smooth scroll, no WebGL.** A product page earns type and layout, not spectacle.
- **Page transitions** are native cross-document view transitions: the new page is wiped in by the
  line. Browsers without them navigate normally.
- **JavaScript is an enhancement.** Without it the page shows a finished example run.
- **Every number is measured.** The demo's answers were computed by Veto's own engine; the proof
  numbers come from the eval and benchmark logs.
