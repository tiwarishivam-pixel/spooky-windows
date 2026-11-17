-- Provider usage metadata only: never store prompts, screenshots, audio, or transcripts.
-- Provider request IDs make retried stream/accounting writes idempotent.
CREATE TABLE provider_usage_events (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  provider TEXT NOT NULL CHECK (provider IN ('anthropic', 'elevenlabs', 'assemblyai')),
  request_id TEXT NOT NULL,
  request_kind TEXT,
  model TEXT,
  usage_kind TEXT NOT NULL CHECK (usage_kind IN ('tokens', 'characters', 'seconds')),
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  cache_write_tokens INTEGER NOT NULL DEFAULT 0,
  cache_read_tokens INTEGER NOT NULL DEFAULT 0,
  web_search_requests INTEGER NOT NULL DEFAULT 0,
  quantity INTEGER NOT NULL DEFAULT 0,
  cost_micros INTEGER NOT NULL DEFAULT 0,
  usage_status TEXT NOT NULL CHECK (usage_status IN ('complete', 'partial')),
  created_at INTEGER NOT NULL,
  UNIQUE (provider, request_id)
);

CREATE INDEX provider_usage_user_created ON provider_usage_events(user_id, created_at DESC);
CREATE INDEX provider_usage_provider_created ON provider_usage_events(provider, created_at DESC);

-- Tracks issued temporary AssemblyAI tokens until the desktop reports the final
-- WebSocket duration; expired prefetch tokens are discarded by daily cleanup.
CREATE TABLE provider_usage_sessions (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  issued_at INTEGER NOT NULL,
  reported_at INTEGER,
  duration_seconds INTEGER,
  cost_micros INTEGER
);

CREATE INDEX provider_usage_sessions_user_issued ON provider_usage_sessions(user_id, issued_at DESC);
