-- Auditable account billing state. Provider prompts, screenshots, audio and transcripts do not belong here.

ALTER TABLE users ADD COLUMN billing_period_start INTEGER;
ALTER TABLE users ADD COLUMN billing_period_end INTEGER;
ALTER TABLE users ADD COLUMN cancel_at_period_end INTEGER NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN stripe_price_id TEXT;

CREATE TABLE credit_ledger (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  credit_type TEXT NOT NULL CHECK (credit_type IN ('question', 'task')),
  event_type TEXT NOT NULL CHECK (event_type IN ('grant', 'reserve', 'commit', 'refund', 'expire', 'adjust')),
  amount_delta INTEGER NOT NULL,
  idempotency_key TEXT NOT NULL UNIQUE,
  request_id TEXT,
  task_id TEXT,
  request_kind TEXT,
  period_key TEXT,
  provider_cost_micros INTEGER,
  created_at INTEGER NOT NULL,
  expires_at INTEGER,
  metadata_json TEXT
);

CREATE INDEX credit_ledger_user_type_period
  ON credit_ledger(user_id, credit_type, period_key, created_at);
CREATE INDEX credit_ledger_request
  ON credit_ledger(user_id, request_id);
CREATE INDEX credit_ledger_task
  ON credit_ledger(user_id, task_id);

-- One row per logical multi-step task, independent of provider-message count.
CREATE TABLE paid_tasks (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  task_kind TEXT NOT NULL CHECK (task_kind IN ('walkthrough', 'computer_use', 'background_agent')),
  period_key TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'completed', 'cancelled', 'failed')),
  steps_used INTEGER NOT NULL DEFAULT 0 CHECK (steps_used >= 0),
  maximum_steps INTEGER NOT NULL DEFAULT 10 CHECK (maximum_steps BETWEEN 1 AND 10),
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  finished_at INTEGER
);

CREATE INDEX paid_tasks_user_period ON paid_tasks(user_id, period_key, created_at);
CREATE INDEX paid_tasks_user_status ON paid_tasks(user_id, status);

-- Stripe retries webhook delivery. Keep the event ID so each invoice can grant credits only once.
CREATE TABLE stripe_webhook_events (
  event_id TEXT PRIMARY KEY,
  event_type TEXT NOT NULL,
  received_at INTEGER NOT NULL,
  processed_at INTEGER,
  processing_status TEXT NOT NULL DEFAULT 'received' CHECK (processing_status IN ('received', 'processed', 'failed')),
  attempt_count INTEGER NOT NULL DEFAULT 0,
  last_error TEXT
);

-- Revocable device sessions replace unrevocable bearer tokens for account operations.
CREATE TABLE account_sessions (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE,
  issued_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL,
  revoked_at INTEGER,
  device_label TEXT
);

CREATE INDEX account_sessions_user_active ON account_sessions(user_id, revoked_at, expires_at);
