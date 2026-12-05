# Veto product page: design

## Brief

- **Subject:** Veto, a service that checks every tool call an AI agent makes before it runs.
- **Audience:** engineers building agents, and people hiring them.
- **Job:** understand it in under a minute, believe it, know how to set it up.
- **Not here:** a live server (Veto has no login), logos, testimonials, invented numbers.

## Concept card

```
Idea:        The page is split in two: your agent's side and the real world. Veto is the line between.
Metaphor:    A tribune stepping in front of an act and saying "veto", Latin for "I forbid".
Signature:   You play the agent. Each call you make crosses the line, waits on it, or stops dead at it.
Emotion:     A firm hand. Nothing gets past by accident.
Motion verb: Cross, or stop dead. Calls arrive at speed; a stopped one compresses against the line.
Screenshot:  A periwinkle and ultramarine strip, an orange line, calls squashed against it or already through.
```

Position is the answer. Left of the line is blocked, on it is waiting for a person, right of it
is allowed. No traffic-light colors, no icons to learn.

Other concepts considered: Roman jury ballots (A, C, N·L for allow, block, ask), which need
explaining; a rubber-stamped form, which could belong to any approval product.

## System

- **Palette:**

  | Role | Value | Use |
  |---|---|---|
  | `agent` | `#e3e8f5` | the agent's side, and the page's ground: pale periwinkle |
  | `world` | `#1e2c6b` | the real world: deep ultramarine |
  | `world-deep` | `#141f4f` | code blocks on the world's side |
  | `ink` | `#131a3d` | text on the agent's side |
  | `soft` | `#46507c` | secondary text on the agent's side |
  | `pale` | `#eef1fb` | text on the world's side |
  | `muted` | `#a9b8ef` | call words once they cross, and labels on the world's side |
  | `rule` | `#b8c3e0` | hairlines |
  | `line` | `#ff5a34` | the line, and the rule that is deciding a call. Nothing else |

  History, 2026-12-05, at the owner's request: pink against dark green felt loud, then two greys
  had no color at all. Now the two sides are one family of blues, so the page is calm, and the
  line is the only warm color, so it is what the eye finds.
- **Type:** Archivo for everything. Its width axis carries meaning: a call that got through is set
  wide, one that was stopped is set condensed. Martian Mono is for code only.
- **Line:** it lives in the stages, the strips where calls are drawn: the hero, How it works and
  Try it. Text sections are full width, so they read quickly. The setup page and the footer keep
  the split layout.
- **Shape:** square corners. The only soft thing is the type.
- **Motion:** `power3.in` to arrive, a hard stop, `power3.out` to pass. 0.5 to 0.9 s. A stopped
  call overshoots in width, not in position. At rest, the waiting call leans on the line by a few
  pixels: somebody still has to decide.

## Layout

Rebuilt 2026-12-05: the owner asked for less text and for animation to do the explaining.

```
Home    hero        headline | one sentence and the two actions
                    stage x=58: five calls run at the line
        how         three steps in a row; stage x=50: one call at a time goes to the line,
                    the deciding rule lights up on it, the answer goes back to the agent
        try it      heading | one sentence; six calls | the answer; stage x=50: your run
        can do      six titles of a few words, three by two, each marked by a piece of line
        rules       on the world's color: six rules in plain words | the YAML Veto reads
        proof       23 ----line---- 0, the 0 counting down from 23 when it comes into view
        footer      split x=76: VETO against the line
Set up              split x=27: step index, sticky | the steps
404                 split x=58: "this page", stopped
```

How it works plays the engine's own answers (lookup allowed, refund 250 waits for a person,
refund 900 blocked). Without motion it shows the last one, still. It runs only while on screen.

## Decisions

- **No loader, no smooth scroll, no WebGL.** A product page earns type and layout, not spectacle.
- **Page transitions** are native cross-document view transitions: the new page is wiped in by the
  line. Browsers without them navigate normally.
- **JavaScript is an enhancement.** Without it the page shows a finished example run.
- **Genericness test:** a generic answer is a dark page, a glowing gradient, three cards and a
  terminal window. Nothing here uses color or cards to say "safe"; the geometry says it.
