-- Feedback: what an admin decided and meant, kept across runs and apart from run history.
-- No foreign key to calls: purging or archiving runs must not erase it, and purging it
-- must not touch calls. `args` are already redacted when they arrive.
CREATE TABLE feedback (
  feedback_id     text PRIMARY KEY,
  call_id         text NOT NULL UNIQUE,
  run_id          text NOT NULL,
  agent_id        text NOT NULL,
  tool            text NOT NULL,
  args            jsonb NOT NULL,
  policy_version  text NOT NULL,
  violations      jsonb NOT NULL,
  outcome         text NOT NULL CHECK (outcome IN ('approved','denied')),
  reviewer        text NOT NULL,
  reason          text NOT NULL,
  scope           text NOT NULL CHECK (scope IN ('this_call','category','suggest')),
  conditions      jsonb NOT NULL,
  learnable       boolean NOT NULL,
  created_at      timestamptz NOT NULL
);
CREATE INDEX feedback_created ON feedback (created_at DESC, feedback_id DESC);
CREATE INDEX feedback_tool ON feedback (tool, created_at DESC);
