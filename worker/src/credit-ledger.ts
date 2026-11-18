/**
 * Credit grants and usage records. The ledger is append-only: balances are
 * calculated from grants, reservations, refunds, expirations and adjustments.
 * Each provider request uses a stable idempotency key so Worker retries cannot
 * spend the same allowance twice.
 */

import type { D1Database } from "./environment.ts";

export type CreditType = "question" | "task";
export type CreditEventType = "grant" | "reserve" | "commit" | "refund" | "expire" | "adjust";

export interface CreditBalance {
  balance: number;
  spent_today: number;
}

export interface CreditEntry {
  id: string;
  user_id: string;
  credit_type: CreditType;
  event_type: CreditEventType;
  amount_delta: number;
  idempotency_key: string;
  request_id: string | null;
  task_id: string | null;
  request_kind: string | null;
  period_key: string | null;
  provider_cost_micros: number | null;
  created_at: number;
  expires_at: number | null;
  metadata_json: string | null;
}

export interface CreditGrant {
  userId: string;
  creditType: CreditType;
  credits: number;
  periodKey: string;
  idempotencyKey: string;
  nowSeconds: number;
  expiresAt?: number;
  reason: string;
}

export interface CreditReservation {
  userId: string;
  creditType: CreditType;
  credits: number;
  periodKey: string;
  requestId: string;
  requestKind: string;
  taskId?: string;
  dailyLimit: number;
  nowSeconds: number;
}

export interface CreditReservationResult {
  reserved: boolean;
  alreadyReserved: boolean;
  balance: number;
  spentToday: number;
}

/** Adds a grant once. Re-delivered invoice or free-period events are harmless. */
export async function grantCredits(database: D1Database, grant: CreditGrant): Promise<boolean> {
  const ledgerEntryId = crypto.randomUUID();
  const insertedEntry = await database
    .prepare(
      `INSERT INTO credit_ledger
         (id, user_id, credit_type, event_type, amount_delta, idempotency_key, period_key, created_at, expires_at, metadata_json)
       VALUES (?1, ?2, ?3, 'grant', ?4, ?5, ?6, ?7, ?8, ?9)
       ON CONFLICT(idempotency_key) DO NOTHING
       RETURNING id`
    )
    .bind(
      ledgerEntryId,
      grant.userId,
      grant.creditType,
      grant.credits,
      grant.idempotencyKey,
      grant.periodKey,
      grant.nowSeconds,
      grant.expiresAt ?? null,
      JSON.stringify({ reason: grant.reason })
    )
    .first<{ id: string }>();
  return insertedEntry !== null;
}

/**
 * Grants Free's calendar-month question allowance once per user and month.
 * Existing installs are initialized lazily when they next use the Worker.
 */
export async function ensureFreeQuestionGrant(
  database: D1Database,
  userId: string,
  credits: number,
  nowSeconds: number
): Promise<string> {
  const date = new Date(nowSeconds * 1000);
  const periodKey = `free:${date.toISOString().slice(0, 7)}`;
  const monthEndSeconds = Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 1) / 1000;
  // Preserve usage from the old counter during a rollout in the middle of a month.
  const legacyUsage = await database.prepare("SELECT usage_month, questions_used FROM users WHERE id = ?1")
    .bind(userId).first<{ usage_month: string; questions_used: number }>();
  const creditsToGrant = legacyUsage?.usage_month === periodKey.slice("free:".length)
    ? Math.max(0, credits - legacyUsage.questions_used)
    : credits;
  await grantCredits(database, {
    userId,
    creditType: "question",
    credits: creditsToGrant,
    periodKey,
    idempotencyKey: `free-grant:${userId}:${periodKey}`,
    nowSeconds,
    expiresAt: monthEndSeconds,
    reason: "free-monthly-allowance",
  });
  return periodKey;
}

/** Current credit balance for a period, excluding grants that have expired. */
export async function getCreditBalance(
  database: D1Database,
  userId: string,
  creditType: CreditType,
  periodKey: string,
  nowSeconds: number
): Promise<number> {
  const row = await database
    .prepare(
      `SELECT COALESCE(SUM(amount_delta), 0) AS balance
       FROM credit_ledger
       WHERE user_id = ?1 AND credit_type = ?2 AND period_key = ?3
         AND (expires_at IS NULL OR expires_at > ?4)`
    )
    .bind(userId, creditType, periodKey, nowSeconds)
    .first<{ balance: number }>();
  return Math.max(0, row?.balance ?? 0);
}

/**
 * Reserves credits atomically. The INSERT's WHERE clause checks both balance
 * and the UTC-day allowance in the same SQLite write, so concurrent requests
 * cannot both spend the last credits.
 */
export async function reserveCredits(
  database: D1Database,
  reservation: CreditReservation
): Promise<CreditReservationResult> {
  const ledgerEntryId = crypto.randomUUID();
  const utcDayStartSeconds = Math.floor(reservation.nowSeconds / 86_400) * 86_400;
  const idempotencyKey = `reserve:${reservation.creditType}:${reservation.requestId}`;
  const insertedEntry = await database
    .prepare(
      `INSERT INTO credit_ledger
         (id, user_id, credit_type, event_type, amount_delta, idempotency_key, request_id, task_id, request_kind, period_key, created_at)
       SELECT ?1, ?2, ?3, 'reserve', -?4, ?5, ?6, ?7, ?8, ?9, ?10
       WHERE
         (SELECT COALESCE(SUM(amount_delta), 0) FROM credit_ledger
          WHERE user_id = ?2 AND credit_type = ?3 AND period_key = ?9
            AND (expires_at IS NULL OR expires_at > ?10)) >= ?4
         AND
         (SELECT COALESCE(SUM(CASE
             WHEN event_type = 'reserve' THEN -amount_delta
             WHEN event_type = 'refund' THEN -amount_delta
             ELSE 0 END), 0)
          FROM credit_ledger
          WHERE user_id = ?2 AND credit_type = ?3 AND created_at >= ?11) + ?4 <= ?12
       ON CONFLICT(idempotency_key) DO NOTHING
       RETURNING id`
    )
    .bind(
      ledgerEntryId,
      reservation.userId,
      reservation.creditType,
      reservation.credits,
      idempotencyKey,
      reservation.requestId,
      reservation.taskId ?? null,
      reservation.requestKind,
      reservation.periodKey,
      reservation.nowSeconds,
      utcDayStartSeconds,
      reservation.dailyLimit
    )
    .first<{ id: string }>();

  const [existingEntry, balance, dailySpent] = await Promise.all([
    database
      .prepare(
        `SELECT id,
           EXISTS(SELECT 1 FROM credit_ledger WHERE idempotency_key = ?2) AS is_refunded
         FROM credit_ledger WHERE idempotency_key = ?1`
      )
      .bind(idempotencyKey, `refund:${reservation.creditType}:${reservation.requestId}`)
      .first<{ id: string; is_refunded: number }>(),
    getCreditBalance(database, reservation.userId, reservation.creditType, reservation.periodKey, reservation.nowSeconds),
    getCreditsSpentToday(database, reservation.userId, reservation.creditType, reservation.nowSeconds),
  ]);
  return {
    reserved: insertedEntry !== null || (existingEntry !== null && !existingEntry.is_refunded),
    alreadyReserved: insertedEntry === null && existingEntry !== null,
    balance,
    spentToday: dailySpent,
  };
}

/** Commits a prior reservation without changing its balance a second time. */
export async function commitCreditReservation(
  database: D1Database,
  requestId: string,
  creditType: CreditType,
  nowSeconds: number
): Promise<boolean> {
  const reservation = await database
    .prepare(
      `SELECT user_id, task_id, request_kind, period_key FROM credit_ledger
       WHERE idempotency_key = ?1 AND event_type = 'reserve'
         AND NOT EXISTS (SELECT 1 FROM credit_ledger WHERE idempotency_key = ?2)`
    )
    .bind(`reserve:${creditType}:${requestId}`, `refund:${creditType}:${requestId}`)
    .first<{ user_id: string; task_id: string | null; request_kind: string | null; period_key: string | null }>();
  if (!reservation) {
    return false;
  }
  const insertedEntry = await database
    .prepare(
      `INSERT INTO credit_ledger
         (id, user_id, credit_type, event_type, amount_delta, idempotency_key, request_id, task_id, request_kind, period_key, created_at, metadata_json)
       VALUES (?1, ?2, ?3, 'commit', 0, ?4, ?5, ?6, ?7, ?8, ?9, ?10)
       ON CONFLICT(idempotency_key) DO NOTHING
       RETURNING id`
    )
    .bind(
      crypto.randomUUID(),
      reservation.user_id,
      creditType,
      `commit:${creditType}:${requestId}`,
      requestId,
      reservation.task_id,
      reservation.request_kind,
      reservation.period_key,
      nowSeconds,
      JSON.stringify({ reason: "request-started" })
    )
    .first<{ id: string }>();
  return insertedEntry !== null;
}

/** Records one completed continuation step once, without consuming another task credit. */
export async function recordTaskStep(
  database: D1Database,
  userId: string,
  taskId: string,
  requestId: string,
  requestKind: string,
  nowSeconds: number
): Promise<boolean> {
  const task = await database.prepare("SELECT period_key FROM paid_tasks WHERE id = ?1 AND user_id = ?2")
    .bind(taskId, userId).first<{ period_key: string }>();
  if (!task) return false;
  const inserted = await database.prepare(
    `INSERT INTO credit_ledger
       (id, user_id, credit_type, event_type, amount_delta, idempotency_key, request_id, task_id, request_kind, period_key, created_at)
     VALUES (?1, ?2, 'task', 'commit', 0, ?3, ?4, ?5, ?6, ?7, ?8)
     ON CONFLICT(idempotency_key) DO NOTHING RETURNING id`
  ).bind(crypto.randomUUID(), userId, `task-step:${requestId}`, requestId, taskId, requestKind, task.period_key, nowSeconds)
    .first<{ id: string }>();
  return inserted !== null;
}

/** Returns credits reserved before any provider output was available. */
export async function refundCreditReservation(
  database: D1Database,
  requestId: string,
  creditType: CreditType,
  nowSeconds: number,
  reason: string
): Promise<boolean> {
  const reservation = await database
    .prepare(
      `SELECT user_id, amount_delta, period_key FROM credit_ledger
       WHERE idempotency_key = ?1 AND event_type = 'reserve'
         AND NOT EXISTS (SELECT 1 FROM credit_ledger WHERE idempotency_key = ?2)`
    )
    .bind(`reserve:${creditType}:${requestId}`, `commit:${creditType}:${requestId}`)
    .first<{ user_id: string; amount_delta: number; period_key: string | null }>();
  if (!reservation) {
    return false;
  }
  const insertedEntry = await database
    .prepare(
      `INSERT INTO credit_ledger
         (id, user_id, credit_type, event_type, amount_delta, idempotency_key, request_id, period_key, created_at, metadata_json)
       VALUES (?1, ?2, ?3, 'refund', ?4, ?5, ?6, ?7, ?8, ?9)
       ON CONFLICT(idempotency_key) DO NOTHING
       RETURNING id`
    )
    .bind(
      crypto.randomUUID(),
      reservation.user_id,
      creditType,
      -reservation.amount_delta,
      `refund:${creditType}:${requestId}`,
      requestId,
      reservation.period_key,
      nowSeconds,
      JSON.stringify({ reason })
    )
    .first<{ id: string }>();
  return insertedEntry !== null;
}

/** Credit units reserved today (UTC); refunds restore the daily allowance. */
export async function getCreditsSpentToday(
  database: D1Database,
  userId: string,
  creditType: CreditType,
  nowSeconds: number
): Promise<number> {
  const utcDayStartSeconds = Math.floor(nowSeconds / 86_400) * 86_400;
  const row = await database
    .prepare(
      `SELECT COALESCE(SUM(CASE
           WHEN event_type = 'reserve' THEN -amount_delta
           WHEN event_type = 'refund' THEN -amount_delta
           ELSE 0 END), 0) AS spent_today
       FROM credit_ledger
       WHERE user_id = ?1 AND credit_type = ?2 AND created_at >= ?3`
    )
    .bind(userId, creditType, utcDayStartSeconds)
    .first<{ spent_today: number }>();
  return Math.max(0, row?.spent_today ?? 0);
}
