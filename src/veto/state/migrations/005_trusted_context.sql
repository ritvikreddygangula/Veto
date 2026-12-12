-- Trusted context: facts the customer's backend supplied with a check (D-041). Kept with the
-- call so a replay or a later review sees what the rules saw. The feedback copy is redacted.
ALTER TABLE calls ADD COLUMN context jsonb NOT NULL DEFAULT '{}';
ALTER TABLE feedback ADD COLUMN context jsonb NOT NULL DEFAULT '{}';
