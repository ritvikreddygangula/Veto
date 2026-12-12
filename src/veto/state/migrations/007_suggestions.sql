-- Suggested rule changes (D-047 to D-050). A suggestion is reviewed once: proposed, then
-- accepted or rejected. Its candidate version is unique so the same change is stored once.
CREATE TABLE suggestions (
  id                text PRIMARY KEY,
  status            text NOT NULL CHECK (status IN ('proposed', 'accepted', 'rejected')),
  template          text NOT NULL,
  tool              text NOT NULL,
  rule_id           text NOT NULL,
  base_version      text NOT NULL,
  candidate_version text NOT NULL UNIQUE,
  content           text NOT NULL,
  scope             jsonb NOT NULL,
  reason            text NOT NULL,
  feedback_ids      jsonb NOT NULL,
  gates             jsonb NOT NULL,
  author            text NOT NULL,
  created_at        timestamptz NOT NULL,
  decided_by        text,
  decided_at        timestamptz,
  decision_reason   text,
  accepted_version  text
);
CREATE INDEX suggestions_status_created ON suggestions (status, created_at DESC);
