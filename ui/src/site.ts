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
