-- Bounded auto-activation (D-051 to D-054): the mode and limits per tool, and one row for
-- every automatic activation, kept as the audit record and the watch state.
CREATE TABLE auto_settings (
  tool       text PRIMARY KEY,
  mode       text NOT NULL CHECK (mode IN ('manual', 'suggest', 'bounded')),
  limits     jsonb NOT NULL,
  updated_by text NOT NULL,
  updated_at timestamptz NOT NULL
);
CREATE TABLE auto_activations (
  id            text PRIMARY KEY,
  tool          text NOT NULL,
  suggestion_id text NOT NULL,
  version       text NOT NULL UNIQUE,
  previous      text NOT NULL,
  diff          jsonb NOT NULL,
  evidence      jsonb NOT NULL,
  gates         jsonb NOT NULL,
  authority     jsonb NOT NULL,
  activated_at  timestamptz NOT NULL,
  watch_until   timestamptz NOT NULL,
  status        text NOT NULL CHECK (status IN ('watching', 'confirmed', 'rolled_back', 'superseded')),
  closed_at     timestamptz,
  close_reason  text,
  outcome       jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX auto_activations_status ON auto_activations (status, activated_at DESC);
CREATE INDEX calls_tool_created ON calls (tool, created_at);
