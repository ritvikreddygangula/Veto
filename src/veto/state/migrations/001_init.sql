-- Spec section 12.
CREATE TABLE runs (
  run_id      text PRIMARY KEY,
  agent_id    text NOT NULL DEFAULT '',
  started_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE calls (
  call_id         text PRIMARY KEY,
  run_id          text NOT NULL REFERENCES runs(run_id),
  seq             integer NOT NULL,
  tool            text NOT NULL,
  args            jsonb NOT NULL,
  decision        text NOT NULL CHECK (decision IN ('allow','block','require_approval')),
  violations      jsonb NOT NULL DEFAULT '[]',
  policy_version  text NOT NULL,
  status          text NOT NULL CHECK (status IN ('blocked','pending_approval','allowed','succeeded','failed')),
  result          jsonb NOT NULL DEFAULT '{}',
  idempotency_key text,
  latency_us      integer NOT NULL,
  created_at      timestamptz NOT NULL DEFAULT now(),
  reported_at     timestamptz,
  UNIQUE (run_id, seq),
  UNIQUE (run_id, idempotency_key)
);
CREATE INDEX calls_run_seq ON calls (run_id, seq);
