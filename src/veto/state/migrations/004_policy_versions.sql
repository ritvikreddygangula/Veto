-- Rule-set versions are immutable. Which one is live is the newest activation row.
CREATE TABLE policy_versions (
  version     text PRIMARY KEY,
  content     text NOT NULL,
  author      text NOT NULL,
  parent      text,
  created_at  timestamptz NOT NULL
);

CREATE TABLE policy_activations (
  activation_id  bigserial PRIMARY KEY,
  version        text NOT NULL REFERENCES policy_versions (version),
  previous       text,
  actor          text NOT NULL,
  at             timestamptz NOT NULL
);
