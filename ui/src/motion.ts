// All behavior: the lanes, the demo, the rule viewer and the copy buttons. The page is complete
// without it. Motion verb: cross, or stop dead.
import { gsap } from 'gsap';
import { answerWord, reasonFor, veto, type Decision } from './site';

const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
const $ = <T extends Element>(s: string, root: ParentNode = document) => root.querySelector<T>(s);
const $$ = <T extends Element>(s: string, root: ParentNode = document) => [...root.querySelectorAll<T>(s)];

/** Send one call at the line from off the left edge. */
function arrive(lane: HTMLElement, delay = 0) {
  const decision = lane.dataset.decision as Decision;
  const from = -(lane.offsetWidth * 0.75);
  const rest = parseFloat(getComputedStyle(lane).getPropertyValue('--w')); // the stylesheet decides
  const why = $<HTMLElement>('.lane__why', lane);
  const tl = gsap.timeline({ delay });
  if (why) tl.from(why, { opacity: 0, duration: 0.3 }, decision === 'allow' ? 0.55 : 0.42);
  if (decision === 'block') {
    // Full speed into the line, then the word takes the hit.
    tl.fromTo(lane, { '--dx': `${from}px`, '--w': 110 }, { '--dx': '0px', duration: 0.42, ease: 'power2.in' }, 0);
    tl.to(lane, { '--w': rest, duration: 0.5, ease: 'back.out(2.2)' }, 0.42);
  } else if (decision === 'require_approval') {
    tl.fromTo(lane, { '--dx': `${from}px`, '--w': 110 }, { '--dx': '0px', '--w': rest, duration: 0.8, ease: 'power3.out' }, 0);
  } else {
    tl.fromTo(lane, { '--dx': `${from}px`, '--w': 80 }, { '--dx': '0px', '--w': rest, duration: 0.9, ease: 'power2.out' }, 0);
  }
  return tl;
}

function hero() {
  const lanes = $$<HTMLElement>('.lanes--hero .lane');
  if (still || !lanes.length) return;
  lanes.forEach((lane, i) => arrive(lane, 0.1 + i * 0.16));
  // At rest the waiting call leans on the line: somebody still has to decide.
  const waiting = lanes.find((l) => l.dataset.decision === 'require_approval');
  if (!waiting) return;
  const lean = gsap.to(waiting, { '--dx': '14px', duration: 1.9, ease: 'sine.inOut', yoyo: true, repeat: -1, paused: true });
  gsap.delayedCall(1.8, () => {
    new IntersectionObserver(([e]) => lean.paused(!e.isIntersecting)).observe(waiting);
  });
}

function tryIt() {
  const run = $<HTMLElement>('[data-run]');
  const answer = $<HTMLElement>('[data-answer]');
  const template = $<HTMLTemplateElement>('[data-lane]');
  const again = $<HTMLButtonElement>('[data-again]');
  const buttons = $$<HTMLButtonElement>('[data-call]');
  if (!run || !answer || !template || !again) return;
  const states = veto.demo.states as Record<string, number[]>;
  let counts = veto.calls.map(() => 0);
  let started = false;

  const say = (word: string, why: string, call: string) => {
    $('.answer__tag', answer)?.remove();
    $('.answer__word', answer)!.textContent = word;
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

    const lane = template!.content.firstElementChild!.cloneNode(true) as HTMLElement;
    lane.dataset.decision = decision;
    $('.sr', lane)!.textContent = `${call.ask}: ${answerWord[decision]}${reason && `, ${reason}`}.`;
    $$('.lane__word', lane).forEach((w) => (w.textContent = call.ask));
    const why = $<HTMLElement>('.lane__why', lane)!;
    why.textContent = answerWord[decision];
    if (reason) why.append(Object.assign(document.createElement('small'), { textContent: reason }));
    run!.append(lane);
    while (run!.children.length > 4) run!.firstElementChild!.remove();

    const messages = policies.map((p) => veto.policies.find((q) => q.id === p)!.message);
    const args = Object.entries(call.args).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(', ');
    say(answerWord[decision], messages.join(' ') || 'No rule stands in the way. The tool runs.', `${call.tool}(${args})`);
    again!.hidden = false;
    if (!still) {
      arrive(lane);
      gsap.from(answer!.children, { x: -24, opacity: 0, duration: 0.45, stagger: 0.05, delay: 0.35, ease: 'power3.out', overwrite: true, clearProps: 'all' });
    }
  }

  buttons.forEach((b) => {
    b.disabled = false;
    b.addEventListener('click', () => press(b.dataset.call!));
  });
  again.addEventListener('click', () => {
    clear();
    say('A new run', 'Veto has seen nothing yet. Make a call.', '');
    again.hidden = true;
    buttons[0].focus();
  });
}

/** The header's piece of line slides to meet the section under it, so the line never breaks. */
function follow() {
  const top = $<HTMLElement>('[data-top]');
  if (!top) return;
  const at = top.offsetHeight + 1;
  const watch = new IntersectionObserver(
    (entries) => entries.forEach((e) => e.isIntersecting && top.style.setProperty('--x', (e.target as HTMLElement).dataset.x!)),
    { rootMargin: `-${at}px 0px -${Math.max(innerHeight - at - 2, 0)}px 0px` },
  );
  $$('.split').forEach((s) => watch.observe(s));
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
        if (!pre.hidden && !still) gsap.from(pre, { x: -32, opacity: 0, duration: 0.4, ease: 'power3.out', overwrite: true, clearProps: 'all' });
      });
    }),
  );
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

document.fonts.ready.then(() => {
  document.documentElement.classList.add('ready');
  hero();
});
tryIt();
follow();
steps();
rules();
copying();
