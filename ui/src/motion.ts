// All behavior: the hero's live run, How it works, the demo, the rule viewer, the proof and the copy
// buttons. The page is complete without it. Motion verb: a call travels to the line, then crosses,
// waits on it, or stops dead.
import { gsap } from 'gsap';
import { glide } from './glide';
import { answerWord, reasonFor, short, signature, veto, type Decision } from './site';

const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
const $ = <T extends Element>(s: string, root: ParentNode = document) => root.querySelector<T>(s);
const $$ = <T extends Element>(s: string, root: ParentNode = document) => [...root.querySelectorAll<T>(s)];
if (!still) document.documentElement.classList.add('motion');

/** Run something only while it is on screen. */
function whileVisible(el: Element, on: (visible: boolean) => void) {
  new IntersectionObserver(([e]) => on(e.isIntersecting)).observe(el);
}

/** Send a call from the agent's edge to where it ends up. The CSS already holds the end. */
function travel(row: HTMLElement, delay = 0) {
  const decision = row.dataset.decision as Decision;
  const chip = $<HTMLElement>('.row__call', row)!;
  const out = $<HTMLElement>('.row__out', row)!;
  const track = $<HTMLElement>('.row__track', row)!;
  const from = 10 - (chip.getBoundingClientRect().left - track.getBoundingClientRect().left);
  const tl = gsap.timeline({ delay });
  tl.set(chip, { x: from, scaleX: 1, opacity: 0 }).set(out, { opacity: 0 }).to(chip, { opacity: 1, duration: 0.2 });
  if (decision === 'block') {
    tl.to(chip, { x: 0, duration: 0.5, ease: 'power2.in' }, 0)
      .to(chip, { scaleX: 0.86, transformOrigin: 'right center', duration: 0.12, ease: 'power2.out' })
      .to(chip, { scaleX: 1, duration: 0.5, ease: 'elastic.out(1, 0.45)' });
  } else if (decision === 'require_approval') {
    tl.to(chip, { x: 0, duration: 0.75, ease: 'power3.out' }, 0);
  } else {
    tl.to(chip, { x: 0, duration: 0.85, ease: 'power2.inOut' }, 0);
  }
  tl.to(out, { opacity: 1, duration: 0.35 }, decision === 'block' ? 0.5 : 0.6);
  return tl;
}

/** The hero's run plays itself, over and over, while it is on screen. */
function hero() {
  const panel = $<HTMLElement>('[data-hero]');
  if (!panel || still) return;
  const rows = $$<HTMLElement>('.row', panel);
  const sum = $$<HTMLElement>('[data-sum] b', panel);
  const live = $<HTMLElement>('.panel__live', panel)!;
  const tally = { allow: 0, require_approval: 0, block: 0 } as Record<Decision, number>;
  const show = () => sum.forEach((b, i) => (b.textContent = String(tally[(['allow', 'require_approval', 'block'] as Decision[])[i]])));
  const loop = gsap.timeline({ repeat: -1, paused: true, repeatDelay: 0.4 });
  loop.call(() => {
    (Object.keys(tally) as Decision[]).forEach((k) => (tally[k] = 0));
    show();
    live.textContent = 'checking';
  });
  rows.forEach((row, i) => {
    loop.add(travel(row), 0.3 + i * 0.7);
    loop.call(() => { tally[row.dataset.decision as Decision] += 1; show(); }, [], 0.3 + i * 0.7 + 0.6);
  });
  loop.call(() => (live.textContent = 'done'), [], '+=0.2');
  loop.to(rows.map((r) => [$('.row__call', r), $('.row__out', r)]).flat(), { opacity: 0, duration: 0.4, stagger: 0.03 }, '+=3');
  whileVisible(panel, (v) => loop.paused(!v));
}

/** The headline rises word by word, once. */
function intro() {
  const h = $<HTMLElement>('[data-split]');
  if (!h || still) return;
  const words = h.textContent!.trim().split(/\s+/);
  h.setAttribute('aria-label', words.join(' '));
  h.replaceChildren(...words.flatMap((w, i) => {
    const outer = Object.assign(document.createElement('span'), { className: 'w' });
    outer.setAttribute('aria-hidden', 'true');
    outer.append(Object.assign(document.createElement('span'), { textContent: w }));
    return i ? [document.createTextNode(' '), outer] : [outer];
  }));
  gsap.from($$('.w > span', h), { yPercent: 105, duration: 0.9, stagger: 0.06, ease: 'power3.out' });
}

type Beat = { call: string; decision: Decision; rule: string; reason: string };

/** How it works: one call at a time goes to the line, the deciding rule lights up on it, the answer
 * goes back. The calls and answers are the engine's own. Without motion the last one stands still. */
function how() {
  const scene = $<HTMLElement>('[data-how]')!;
  const steps = $$<HTMLElement>('[data-how-steps] li');
  if (!scene || still) return;
  const beats = JSON.parse(scene.dataset.how!) as Beat[];
  const pos = $<HTMLElement>('[data-how-pos]', scene)!;
  const call = $<HTMLElement>('[data-how-call]', scene)!;
  const rule = $<HTMLElement>('[data-how-rule]', scene)!;
  const answer = $<HTMLElement>('[data-how-answer]', scene)!;
  steps[0].parentElement!.classList.add('is-live');
  const on = (i: number) => steps.forEach((s, j) => s.classList.toggle('is-on', i === j));

  let current: gsap.core.Timeline | undefined;
  let visible = false;
  function play(i: number) {
    const beat = beats[i];
    pos.dataset.decision = beat.decision;
    call.textContent = beat.call;
    rule.textContent = beat.rule;
    answer.dataset.decision = beat.decision;
    $('b', answer)!.textContent = answerWord[beat.decision];
    $('span', answer)!.textContent = beat.reason || 'the tool runs';
    gsap.set(call, { x: 0, scaleX: 1 });
    const left = call.getBoundingClientRect().left - scene.getBoundingClientRect().left;
    const line = (parseFloat(getComputedStyle(scene).getPropertyValue('--x')) / 100) * scene.clientWidth;
    const start = 24 - left;
    const wait = line - call.offsetWidth - 48 - left; // just short of the line, while Veto checks
    const tl = gsap.timeline({ onComplete: () => play((i + 1) % beats.length), paused: !visible });
    tl.call(() => on(0))
      .set(call, { x: start, opacity: 0 })
      .set([rule, answer], { opacity: 0 })
      .to(call, { opacity: 1, duration: 0.3 })
      .to(call, { x: wait, duration: 0.9, ease: 'power2.inOut' }, '<')
      .call(() => on(1))
      .fromTo(rule, { opacity: 0, y: -8 }, { opacity: 1, y: 0, duration: 0.35, ease: 'power3.out' }, '+=0.1')
      .call(() => on(2), [], '+=0.7');
    if (beat.decision === 'block') {
      tl.to(call, { x: 0, duration: 0.28, ease: 'power2.in' })
        .to(call, { scaleX: 0.86, transformOrigin: 'right center', duration: 0.12 })
        .to(call, { scaleX: 1, duration: 0.5, ease: 'elastic.out(1, 0.45)' });
    } else {
      tl.to(call, { x: 0, duration: 0.75, ease: 'power3.out' });
    }
    tl.fromTo(answer, { opacity: 0, x: 40 }, { opacity: 1, x: 0, duration: 0.5, ease: 'power3.out' }, '-=0.3')
      .to([call, rule, answer], { opacity: 0, duration: 0.4 }, '+=2');
    current = tl;
  }
  whileVisible(scene, (v) => {
    visible = v;
    if (!current) play(0);
    current!.paused(!v);
  });
}

function tryIt() {
  const run = $<HTMLElement>('[data-run]');
  const answer = $<HTMLElement>('[data-answer]');
  const template = $<HTMLTemplateElement>('[data-row]');
  const again = $<HTMLButtonElement>('[data-again]');
  const buttons = $$<HTMLButtonElement>('[data-call]');
  if (!run || !answer || !template || !again) return;
  const states = veto.demo.states as Record<string, number[]>;
  let counts = veto.calls.map(() => 0);
  let started = false;

  const say = (word: string, decision: string, why: string, call: string) => {
    $('.answer__tag', answer)?.remove();
    const w = $<HTMLElement>('.answer__word', answer)!;
    w.textContent = word;
    w.dataset.decision = decision;
    $('.answer__why', answer)!.textContent = why;
    $('.answer__call', answer)!.textContent = call;
  };
  const clear = () => {
    run.replaceChildren();
    counts = veto.calls.map(() => 0);
    started = true;
  };

  function press(id: string) {
    if (!started) clear();
    const c = veto.calls.findIndex((x) => x.id === id);
    const call = veto.calls[c];
    const { decision: d, policies } = veto.demo.answers[states[counts.join('')][c]];
    const decision = d as Decision;
    counts[c] = Math.min(counts[c] + 1, 2);
    const reason = reasonFor(decision, policies);

    const row = template!.content.firstElementChild!.cloneNode(true) as HTMLElement;
    row.dataset.decision = decision;
    $('.sr', row)!.textContent = `${call.ask}: ${answerWord[decision]}${reason && `, ${reason}`}.`;
    $('.row__call', row)!.textContent = short(call).replace('(', '(\u200b'); // lets a long call wrap after the bracket
    $('.row__out b', row)!.textContent = answerWord[decision];
    $('.row__out small', row)!.textContent = reason || 'the tool ran';
    run!.append(row);
    while (run!.children.length > 4) run!.firstElementChild!.remove();

    const messages = policies.map((p) => veto.policies.find((q) => q.id === p)!.message);
    say(answerWord[decision], decision, messages.join(' ') || 'No rule stands in the way. The tool runs.', signature(call));
    again!.hidden = false;
    if (!still) {
      travel(row);
      gsap.from(answer!.children, { y: 12, opacity: 0, duration: 0.45, stagger: 0.05, ease: 'power3.out', overwrite: true, clearProps: 'all' });
    }
  }

  buttons.forEach((b) => {
    b.disabled = false;
    b.addEventListener('click', () => press(b.dataset.call!));
  });
  again.addEventListener('click', () => {
    clear();
    say('A new run', '', 'Veto has seen nothing yet. Make a call.', '');
    again.hidden = true;
    buttons[0].focus();
  });
}

/** Cards come in as they are reached, a little apart. */
function reveal() {
  const items = $$<HTMLElement>('[data-reveal]');
  if (still) return;
  items.forEach((el, i) => el.style.setProperty('--i', String(i % 3)));
  const watch = new IntersectionObserver((entries, o) => entries.forEach((e) => {
    if (!e.isIntersecting) return;
    e.target.classList.add('in');
    o.unobserve(e.target);
  }), { rootMargin: '0px 0px -10% 0px' });
  items.forEach((el) => watch.observe(el));
}

/** The bars fill, and the 0 starts where we started and counts down. */
function proof() {
  const bars = $$<HTMLElement>('[data-bar] .bar__fill');
  const b = $<HTMLElement>('[data-count-from]');
  if (!b || still) return;
  const to = Number(b.textContent);
  const n = { v: Number(b.dataset.countFrom) };
  b.textContent = String(n.v);
  bars.forEach((f) => f.style.setProperty('--v', '0'));
  new IntersectionObserver(([e], o) => {
    if (!e.isIntersecting) return;
    o.disconnect();
    const first = bars[0];
    gsap.fromTo(first, { '--v': 0 }, { '--v': 1, duration: 1, ease: 'power3.out' });
    // Quick, and only once the whole number is in view, so no one reads a number in between.
    gsap.to(n, { v: to, duration: 0.6, delay: 0.2, ease: 'power2.out', onUpdate: () => (b.textContent = String(Math.round(n.v))) });
  }, { threshold: 1 }).observe(b);
}

/** Mark the step being read in the setup page's index. */
function steps() {
  const links = $$<HTMLAnchorElement>('[data-step]');
  if (!links.length) return;
  const watch = new IntersectionObserver(
    (entries) =>
      entries.forEach((e) => {
        if (!e.isIntersecting) return;
        links.forEach((a) => (a.hash === `#${e.target.id}` ? a.setAttribute('aria-current', 'step') : a.removeAttribute('aria-current')));
      }),
    { rootMargin: '-25% 0px -70% 0px' },
  );
  links.forEach((a) => watch.observe($(a.hash)!));
}

function rules() {
  const buttons = $$<HTMLButtonElement>('[data-rule]');
  buttons.forEach((b) =>
    b.addEventListener('click', () => {
      buttons.forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      $$<HTMLElement>('[data-source]').forEach((pre) => {
        pre.hidden = pre.dataset.source !== b.dataset.rule;
        if (!pre.hidden && !still) gsap.from(pre, { y: 10, opacity: 0, duration: 0.4, ease: 'power3.out', overwrite: true, clearProps: 'all' });
      });
    }),
  );
}

// Tabs that show one pane at a time: [data-tabs] holds [data-tab] buttons and [data-pane]s.
// The pill under the pressed tab slides to the next one.
function tabs() {
  $$<HTMLElement>('[data-tabs]').forEach((box) => {
    const buttons = $$<HTMLButtonElement>('[data-tab]', box);
    const seg = $<HTMLElement>('[data-seg]', box);
    const g = seg && glide(seg, buttons.find((x) => x.getAttribute('aria-pressed') === 'true') ?? null);
    buttons.forEach((b) =>
      b.addEventListener('click', () => {
        buttons.forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
        g?.rest(b);
        $$<HTMLElement>('[data-pane]', box).forEach((pane) => (pane.hidden = pane.dataset.pane !== b.dataset.tab));
      }),
    );
  });
}

function copying() {
  if (!navigator.clipboard) return;
  $$<HTMLButtonElement>('[data-copy]').forEach((b) => {
    b.hidden = false;
    const label = $('[data-copy-label]', b)!;
    b.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(b.dataset.copy!);
        label.textContent = 'Copied';
      } catch {
        label.textContent = 'Not copied';
      }
      setTimeout(() => (label.textContent = 'Copy'), 1600);
    });
  });
}

intro();
document.fonts.ready.then(() => {
  document.documentElement.classList.add('ready');
  hero();
  how();
});
tryIt();
reveal();
proof();
steps();
rules();
tabs();
copying();
