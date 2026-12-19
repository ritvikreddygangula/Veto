import data from './generated/veto.json';

export const veto = data;
export type Decision = 'allow' | 'block' | 'require_approval';

const base = import.meta.env.BASE_URL.replace(/\/?$/, '/');
export const path = (p = '') => base + p;

export const links = {
  github: 'https://github.com/ritvikreddygangula/Veto',
  pypi: 'https://pypi.org/project/veto-guard/',
  evals: 'https://github.com/ritvikreddygangula/Veto/blob/main/docs/EVAL_LOG.md',
  benchmarks: 'https://github.com/ritvikreddygangula/Veto/blob/main/docs/BENCHMARKS.md',
};

/** Ways to reach the person who makes Veto, in the order they show. Leave one out to hide it. */
export const contact: { label: string; handle: string; href: string; icon: 'mail' | 'x' | 'github' | 'web' }[] = [
  { label: 'Email', handle: 'ritvikreddygangula@gmail.com', href: 'mailto:ritvikreddygangula@gmail.com?subject=Veto', icon: 'mail' },
  { label: 'X', handle: '@ritvikreddyg', href: 'https://x.com/ritvikreddyg', icon: 'x' },
  { label: 'GitHub', handle: '@ritvikreddygangula', href: 'https://github.com/ritvikreddygangula', icon: 'github' },
  { label: 'Portfolio', handle: 'ritvikreddy.dev', href: 'https://ritvikreddy.dev', icon: 'web' },
];

export const answerWord: Record<Decision, string> = {
  allow: 'Allowed',
  block: 'Blocked',
  require_approval: 'Needs a person',
};

/** What each starter rule says, short enough to sit beside a call. */
export const shortReason: Record<string, string> = {
  'refund-requires-order-lookup': 'the order was never looked up',
  'refund-amount-cap': 'above the 500 cap',
  'refund-amount-positive': 'not above zero',
  'refund-large-needs-approval': 'above 100',
  'email-recipient-allowlist': 'outside the company',
  'repeat-call-loop': 'the same call, a third time',
};

const index = (id: string) => veto.calls.findIndex((c) => c.id === id);

/** Play calls in one run, reading each answer from the engine's table. */
export function play(ids: string[]) {
  const counts = veto.calls.map(() => 0);
  return ids.map((id) => {
    const c = index(id);
    const states = veto.demo.states as Record<string, number[]>;
    const answer = veto.demo.answers[states[counts.join('')][c]];
    counts[c] = Math.min(counts[c] + 1, 2);
    return { call: veto.calls[c], decision: answer.decision as Decision, policies: answer.policies };
  });
}

export function reasonFor(decision: Decision, policies: string[]) {
  if (decision === 'allow') return '';
  // The rule that decided it: a blocking one for a block, the approval one for a wait.
  const effect = decision === 'block' ? 'block' : 'require_approval';
  const id = policies.find((p) => veto.policies.find((q) => q.id === p)?.effect === effect);
  return id ? shortReason[id] : '';
}

/** A call the way an agent writes it: issue_refund("A-1001", 900). */
export function signature(call: { tool: string; args: Record<string, unknown> }) {
  return `${call.tool}(${Object.values(call.args).map((v) => JSON.stringify(v)).join(', ')})`;
}

// The argument that decides the answer, so a call fits on its side of the line.
const keyArg: Record<string, string> = { lookup_order: 'order_id', issue_refund: 'amount', send_email: 'to' };
export function short(call: { tool: string; args: Record<string, unknown> }) {
  const k = keyArg[call.tool];
  return k && k in call.args ? `${call.tool}(${JSON.stringify(call.args[k])})` : signature(call);
}

/** For links that leave the site: a new tab, no access back to this page, and a spoken note. */
export const external = { target: '_blank', rel: 'noopener noreferrer', 'aria-describedby': 'new-tab' } as const;
const outside = (href: string) => /^https?:/.test(href);
export const away = (href: string) => (outside(href) ? external : {});
