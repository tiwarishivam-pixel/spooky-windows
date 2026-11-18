-- Content-free provider and Worker failures for the owner dashboard.
CREATE TABLE operational_events (
  id TEXT PRIMARY KEY,
  user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
  provider TEXT NOT NULL CHECK (provider IN ('worker', 'anthropic', 'elevenlabs', 'assemblyai')),
  event_type TEXT NOT NULL CHECK (event_type IN ('request_failed', 'unhandled_error')),
  status_code INTEGER NOT NULL,
  created_at INTEGER NOT NULL
);

CREATE INDEX operational_events_created ON operational_events(created_at DESC);
CREATE INDEX operational_events_provider_created ON operational_events(provider, created_at DESC);
