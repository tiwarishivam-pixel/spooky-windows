-- Track the daily Stripe-to-D1 subscription reconciliation cursor per account.
ALTER TABLE users ADD COLUMN stripe_last_synced_at INTEGER;
