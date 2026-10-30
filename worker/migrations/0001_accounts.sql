-- Spooky accounts: who signed in, their plan, what they used this month,
-- the sign-in codes waiting to be typed, and the rate limit counters.

CREATE TABLE users (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  created_at INTEGER NOT NULL,
  -- 'free' or 'pro'. Only the Stripe webhook turns a user into 'pro'.
  plan TEXT NOT NULL DEFAULT 'free',
  stripe_customer_id TEXT UNIQUE,
  stripe_subscription_id TEXT,
  stripe_subscription_status TEXT,
  -- Usage is counted per calendar month in UTC, for example '2026-10'.
  -- The first request of a new month starts the counters again from zero.
  usage_month TEXT NOT NULL,
  questions_used INTEGER NOT NULL DEFAULT 0,
  -- Pointing checks and the onboarding demo. They cost no question, but on
  -- the free plan they are capped per question asked, so they can't be used
  -- as free questions.
  helper_requests_used INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE sign_in_codes (
  email TEXT PRIMARY KEY,
  -- HMAC of the code, so the database alone can't be used to sign in.
  code_hash TEXT NOT NULL,
  sent_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL,
  attempts_left INTEGER NOT NULL
);

-- Fixed-window counters: one row per (limit, user or IP or email).
CREATE TABLE rate_limit_windows (
  bucket TEXT PRIMARY KEY,
  window_start INTEGER NOT NULL,
  request_count INTEGER NOT NULL
);
