-- Owner dashboard access audit. Keep operational metadata only; never store model content.
CREATE TABLE admin_audit_events (
  id TEXT PRIMARY KEY,
  admin_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  action TEXT NOT NULL,
  target_user_id TEXT,
  created_at INTEGER NOT NULL
);

CREATE INDEX admin_audit_created ON admin_audit_events(created_at DESC);
