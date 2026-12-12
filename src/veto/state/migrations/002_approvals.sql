-- Approvals: a held call can become approved or denied, with who, why and when.
ALTER TABLE calls DROP CONSTRAINT calls_status_check;
ALTER TABLE calls ADD CONSTRAINT calls_status_check
  CHECK (status IN ('blocked','pending_approval','approved','denied','allowed','succeeded','failed'));
ALTER TABLE calls
  ADD COLUMN reviewer text,
  ADD COLUMN review_reason text,
  ADD COLUMN reviewed_at timestamptz;

-- Listing held calls scans only the held ones, however large the calls table gets.
CREATE INDEX calls_pending ON calls (created_at, call_id) WHERE status = 'pending_approval';
