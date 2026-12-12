-- Shadow testing (D-043 to D-045). The candidate slot is append-only like activations: the
-- newest row is current, and a null version means the slot was cleared.
CREATE TABLE shadow_candidates (
  set_id   bigserial PRIMARY KEY,
  version  text REFERENCES policy_versions(version),
  actor    text NOT NULL,
  at       timestamptz NOT NULL
);

-- What the candidate decided for a call, written after the active answer was returned.
ALTER TABLE calls ADD COLUMN shadow jsonb;
CREATE INDEX calls_shadow_version ON calls ((shadow->>'version')) WHERE shadow IS NOT NULL;
