-- Observe mode (D-055): what the rules decided when the call was let through anyway.
ALTER TABLE calls ADD COLUMN observed_decision text;
