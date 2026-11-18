-- Content-free owner notification delivery state; safe to retry after a Resend failure.
CREATE TABLE owner_alerts (
  alert_key TEXT PRIMARY KEY,
  alert_type TEXT NOT NULL CHECK (alert_type IN ('provider_spend', 'operational_errors')),
  period_key TEXT NOT NULL,
  threshold_value INTEGER NOT NULL,
  observed_value INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending', 'sent')) DEFAULT 'pending',
  attempt_count INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  sent_at INTEGER
);

CREATE INDEX owner_alerts_status_created ON owner_alerts(status, created_at);
