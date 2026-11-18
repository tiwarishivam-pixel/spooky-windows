-- Internal per-Pro-cycle provider-cost reservations. Customers see only their
-- included question/task credits; this table contains cost metadata only.
CREATE TABLE provider_cost_reservations (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  period_start INTEGER NOT NULL,
  provider TEXT NOT NULL CHECK (provider IN ('anthropic', 'elevenlabs', 'assemblyai')),
  request_id TEXT NOT NULL,
  reserved_cost_micros INTEGER NOT NULL CHECK (reserved_cost_micros >= 0),
  actual_cost_micros INTEGER CHECK (actual_cost_micros >= 0),
  status TEXT NOT NULL CHECK (status IN ('reserved', 'settled', 'released')),
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE (provider, request_id)
);

CREATE INDEX provider_cost_reservations_user_period
  ON provider_cost_reservations(user_id, period_start, status);
