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
Screenshot:  Two quiet grey halves, a red line, words squashed against it or already through.
```

Position is the answer. Left of the line is blocked, on it is waiting for a person, right of it
is allowed. No traffic-light colors, no icons to learn.

Other concepts considered: Roman jury ballots (A, C, N·L for allow, block, ask), which need
explaining; a rubber-stamped form, which could belong to any approval product.

## System

- **Palette:**

  | Role | Value | Use |
  |---|---|---|
  | `agent` | `#f4f3ef` | the agent's side, warm off-white |
  | `world` | `#e2e5e3` | the real world, a cooler grey one step darker |
  | `ink` | `#1f2427` | all text, and the code blocks |
  | `muted` | `#4d5b61` | call words once they are on the world side |
  | `pale` | `#ecedea` | text on ink |
  | `rule` | `#cdd2d0` | hairlines between the call buttons |
  | `line` | `#d4442e` | the line, and nothing else: never text, never decoration |

  Changed 2026-12-05 at the owner's request: pink against dark green felt loud. The halves now
  differ by temperature and one step of value, so the red line is the only strong color on the
  page. Type was set smaller and lighter at the same time; the large words are the call lanes,
  the two proof numbers and the closing "Veto".
- **Type:** Archivo for everything. Its width axis carries meaning: a call that got through is set
  wide, one that was stopped is set condensed. Martian Mono is for code only.
- **Line:** one continuous red path from the header to the footer. Each section sets its position
  (`x`), and a horizontal step joins it to the last one.
- **Shape:** square corners. The only soft thing is the type.
- **Motion:** `power3.in` to arrive, a hard stop, `power3.out` to pass. 0.5 to 0.9 s. A stopped
  call overshoots in width, not in position. At rest, the waiting call leans on the line by a few
  pixels: somebody still has to decide.

## Layout

```
Home    hero     x=58  headline left | five calls run at the line across both halves
        try it   x=50  pick a call | the answer; lanes of your run across both halves
        can do   x=30  heading, sticky | long list
        rules    x=60  the rule's source | six rules in plain words
        proof    x=40  what we tested | the two big numbers
        footer   x=76  VETO against the line | a strip
Set up           x=27  step index, sticky | the steps
404              x=58  "this page", stopped
```

On a phone each half becomes its own row. The other side stays visible as a narrow strip, so the
line keeps stepping down the page.

## Decisions

- **No loader, no smooth scroll, no WebGL.** A product page earns type and layout, not spectacle.
- **Page transitions** are native cross-document view transitions: the new page is wiped in by the
  line. Browsers without them navigate normally.
- **JavaScript is an enhancement.** Without it the page shows a finished example run.
- **Genericness test:** a generic answer is a dark page, a glowing gradient, three cards and a
  terminal window. Nothing here uses color or cards to say "safe"; the geometry says it.
