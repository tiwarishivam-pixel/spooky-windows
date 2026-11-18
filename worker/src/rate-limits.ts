/**
 * Fixed-window rate limits kept in D1: one row per limit and subject (a
 * user, an IP address or an email). Cloudflare's own rate limiting binding
 * is per data centre and approximate; this is exact, and the tests can run it.
 */

import type { D1Database } from "./environment.ts";

export interface RateLimit {
  name: string;
  limit: number;
  windowSeconds: number;
}

export const RATE_LIMITS = {
  // Sign-in: each code request sends an email, and codes must not be guessable by brute force.
  signInCodeRequestsPerEmail: { name: "sign-in-code-email", limit: 5, windowSeconds: 3600 },
  signInCodeRequestsPerIp: { name: "sign-in-code-ip", limit: 20, windowSeconds: 3600 },
  signInAttemptsPerIp: { name: "sign-in-attempt-ip", limit: 30, windowSeconds: 3600 },
  // A person asks a question every several seconds at most, even in hands-free mode.
  // The daily cap is the fair-use limit behind Pro's "unlimited".
  questionsPerUser: { name: "question", limit: 40, windowSeconds: 300 },
  questionsPerUserPerDay: { name: "question-day", limit: 600, windowSeconds: 86_400 },
  helperRequestsPerUser: { name: "helper", limit: 40, windowSeconds: 300 },
  // Pro's "unlimited" covers talking, not tasks: these keep the cost of one subscriber sensible.
  agentTasksPerUserPerMonth: { name: "agent-task", limit: 150, windowSeconds: 30 * 86_400 },
  agentStepsPerUserPerDay: { name: "agent-step", limit: 300, windowSeconds: 86_400 },
  // One answer is spoken in several pieces, so speech needs a much higher limit.
  speechRequestsPerUser: { name: "speech", limit: 300, windowSeconds: 300 },
  transcriptionTokensPerUser: { name: "transcription-token", limit: 60, windowSeconds: 300 },
  accountRequestsPerUser: { name: "account", limit: 120, windowSeconds: 300 },
  billingRequestsPerUser: { name: "billing", limit: 20, windowSeconds: 3600 },
} satisfies Record<string, RateLimit>;

export interface RateLimitResult {
  isAllowed: boolean;
  retryAfterSeconds: number;
}

/** Counts this request against the limit and says whether it is still within it. */
export async function checkRateLimit(
  database: D1Database,
  rateLimit: RateLimit,
  subject: string,
  nowSeconds: number
): Promise<RateLimitResult> {
  const windowStart = Math.floor(nowSeconds / rateLimit.windowSeconds) * rateLimit.windowSeconds;
  // One statement, so two requests at the same moment can't both read the old count.
  const counterRow = await database
    .prepare(
      `INSERT INTO rate_limit_windows (bucket, window_start, request_count) VALUES (?1, ?2, 1)
       ON CONFLICT(bucket) DO UPDATE SET
         request_count = CASE WHEN rate_limit_windows.window_start = excluded.window_start
                              THEN rate_limit_windows.request_count + 1 ELSE 1 END,
         window_start = excluded.window_start
       RETURNING request_count`
    )
    .bind(`${rateLimit.name}:${subject}`, windowStart)
    .first<{ request_count: number }>();
  const requestCount = counterRow?.request_count ?? 1;
  return {
    isAllowed: requestCount <= rateLimit.limit,
    retryAfterSeconds: Math.max(1, windowStart + rateLimit.windowSeconds - nowSeconds),
  };
}

/** Run daily: windows older than a day and expired sign-in codes are of no use any more. */
export async function deleteExpiredRows(database: D1Database, nowSeconds: number): Promise<void> {
  await database.prepare("DELETE FROM rate_limit_windows WHERE window_start < ?1").bind(nowSeconds - 86_400).run();
  await database.prepare("DELETE FROM sign_in_codes WHERE expires_at < ?1").bind(nowSeconds).run();
  await database.prepare("DELETE FROM account_sessions WHERE revoked_at IS NOT NULL OR expires_at <= ?1").bind(nowSeconds).run();
  await database.prepare(
    `UPDATE paid_tasks SET status = 'paused', updated_at = ?1, finished_at = ?1
     WHERE status = 'active' AND updated_at < ?2`
  ).bind(nowSeconds, nowSeconds - 86_400).run();
  const usageCutoff = nowSeconds - 365 * 86_400;
  await database.prepare("DELETE FROM credit_ledger WHERE created_at < ?1 AND event_type IN ('reserve', 'commit', 'refund')")
    .bind(usageCutoff).run();
  await database.prepare("DELETE FROM paid_tasks WHERE created_at < ?1").bind(usageCutoff).run();
  await database.prepare("DELETE FROM admin_audit_events WHERE created_at < ?1").bind(usageCutoff).run();
  await database.prepare("DELETE FROM stripe_webhook_events WHERE received_at < ?1").bind(usageCutoff).run();
  await database.prepare("DELETE FROM operational_events WHERE created_at < ?1").bind(usageCutoff).run();
  await database.prepare("DELETE FROM owner_alerts WHERE created_at < ?1").bind(usageCutoff).run();
  await database.prepare("DELETE FROM provider_usage_events WHERE created_at < ?1").bind(usageCutoff).run();
  await database.prepare("DELETE FROM provider_cost_reservations WHERE created_at < ?1").bind(usageCutoff).run();
  await database.prepare("DELETE FROM provider_usage_sessions WHERE reported_at IS NULL AND issued_at < ?1")
    .bind(nowSeconds - 86_400).run();
  await database.prepare("DELETE FROM provider_usage_sessions WHERE issued_at < ?1").bind(usageCutoff).run();
}
