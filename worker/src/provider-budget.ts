import type { D1Database, Env } from "./environment.ts";
import { anthropicCostMicros } from "./provider-usage.ts";

export const DEFAULT_PRO_PROVIDER_BUDGET_MICROS = 10_000_000;
const MAX_ASSEMBLYAI_SESSION_SECONDS = 10_800;

export type BudgetProvider = "anthropic" | "elevenlabs" | "assemblyai";

export interface ProviderBudgetState {
  periodStart: number;
  limitMicros: number;
  usedMicros: number;
  reservedMicros: number;
  exhausted: boolean;
}

/**
 * Atomically reserves estimated provider cost inside the user's active Pro cycle.
 * A reservation is replaced by metered cost when usage arrives, or released if
 * the upstream request fails. Costs are integer USD micros and never include content.
 */
export async function reserveProviderCost(
  db: D1Database,
  env: Env,
  input: {
    userId: string;
    periodStart: number;
    provider: BudgetProvider;
    requestId: string;
    estimatedCostMicros: number;
    nowSeconds: number;
  }
): Promise<boolean> {
  const reserveMicros = Math.max(0, Math.ceil(input.estimatedCostMicros));
  const limitMicros = proProviderBudgetMicros(env);
  const inserted = await db.prepare(
    `INSERT INTO provider_cost_reservations
       (id, user_id, period_start, provider, request_id, reserved_cost_micros, status, created_at, updated_at)
     SELECT ?1, ?2, ?3, ?4, ?5, ?6, 'reserved', ?7, ?7
     WHERE EXISTS (
       SELECT 1 FROM users WHERE id = ?2 AND plan = 'pro'
         AND billing_period_start = ?3 AND billing_period_end > ?7
     )
       AND ?6 <= ?8
       AND (
         SELECT COALESCE(SUM(CASE
           WHEN status = 'settled' THEN actual_cost_micros
           WHEN status = 'reserved' THEN reserved_cost_micros
           ELSE 0 END), 0)
         FROM provider_cost_reservations
         WHERE user_id = ?2 AND period_start = ?3 AND status IN ('reserved', 'settled')
       ) + ?6 <= ?8
     ON CONFLICT(provider, request_id) DO NOTHING
     RETURNING id`
  ).bind(
    crypto.randomUUID(), input.userId, input.periodStart, input.provider, input.requestId,
    reserveMicros, input.nowSeconds, limitMicros
  ).first<{ id: string }>();

  if (inserted) return true;
  const existing = await db.prepare(
    `SELECT status, user_id, period_start FROM provider_cost_reservations
     WHERE provider = ?1 AND request_id = ?2`
  ).bind(input.provider, input.requestId).first<{ status: string; user_id: string; period_start: number }>();
  return existing?.user_id === input.userId && existing.period_start === input.periodStart &&
    (existing.status === "reserved" || existing.status === "settled");
}

export async function settleProviderCost(
  db: D1Database,
  input: { userId: string; provider: BudgetProvider; requestId: string; actualCostMicros: number; nowSeconds: number }
): Promise<void> {
  await db.prepare(
    `UPDATE provider_cost_reservations
     SET status = 'settled', actual_cost_micros = ?4, updated_at = ?5
     WHERE user_id = ?1 AND provider = ?2 AND request_id = ?3 AND status IN ('reserved', 'settled')`
  ).bind(input.userId, input.provider, input.requestId, Math.max(0, Math.ceil(input.actualCostMicros)), input.nowSeconds).run();
}

export async function releaseProviderCost(
  db: D1Database,
  input: { userId: string; provider: BudgetProvider; requestId: string; nowSeconds: number }
): Promise<void> {
  await db.prepare(
    `UPDATE provider_cost_reservations SET status = 'released', actual_cost_micros = NULL, updated_at = ?4
     WHERE user_id = ?1 AND provider = ?2 AND request_id = ?3 AND status = 'reserved'`
  ).bind(input.userId, input.provider, input.requestId, input.nowSeconds).run();
}

export async function getProProviderBudgetState(
  db: D1Database,
  env: Env,
  userId: string,
  nowSeconds: number
): Promise<ProviderBudgetState | null> {
  const user = await db.prepare(
    `SELECT plan, billing_period_start, billing_period_end FROM users WHERE id = ?1`
  ).bind(userId).first<{ plan: string; billing_period_start: number | null; billing_period_end: number | null }>();
  if (user?.plan !== "pro" || !user.billing_period_start || !user.billing_period_end || user.billing_period_end <= nowSeconds) {
    return null;
  }
  const totals = await db.prepare(
    `SELECT COALESCE(SUM(CASE WHEN status = 'settled' THEN actual_cost_micros ELSE 0 END), 0) AS used_micros,
       COALESCE(SUM(CASE WHEN status = 'reserved' THEN reserved_cost_micros ELSE 0 END), 0) AS reserved_micros
     FROM provider_cost_reservations WHERE user_id = ?1 AND period_start = ?2 AND status IN ('reserved', 'settled')`
  ).bind(userId, user.billing_period_start).first<{ used_micros: number; reserved_micros: number }>();
  const limitMicros = proProviderBudgetMicros(env);
  const usedMicros = Math.max(0, Math.floor(Number(totals?.used_micros ?? 0)));
  const reservedMicros = Math.max(0, Math.floor(Number(totals?.reserved_micros ?? 0)));
  return {
    periodStart: user.billing_period_start,
    limitMicros,
    usedMicros,
    reservedMicros,
    exhausted: usedMicros + reservedMicros >= limitMicros,
  };
}

export function proProviderBudgetMicros(env: Env): number {
  const configured = Number(env.PRO_USER_PROVIDER_BUDGET_USD);
  const dollars = Number.isFinite(configured) && configured > 0 ? configured : 10;
  return Math.round(dollars * 1_000_000);
}

/** Reserve the maximum duration accepted by the usage reporter before opening a direct WS token. */
export function estimateAssemblyAIReservationMicros(): number {
  // A session can be reported for up to three hours; reserve that maximum while it is open.
  return Math.ceil(MAX_ASSEMBLYAI_SESSION_SECONDS * 125);
}

export function estimateElevenLabsReservationMicros(characters: number): number {
  return Math.ceil(Math.max(0, characters) * 50);
}

export function estimateAnthropicReservationMicros(requestBodyText: string, requestKind: string): number {
  let body: any;
  try {
    body = JSON.parse(requestBodyText);
  } catch {
    return DEFAULT_PRO_PROVIDER_BUDGET_MICROS;
  }
  const imageCount = countImages(body?.messages ?? []);
  const textCharacters = countTextCharacters(body);
  const estimatedInputTokens = Math.ceil(textCharacters / 3) + imageCount * 2_000 + 1_000;
  const model = typeof body?.model === "string" ? body.model : "claude-sonnet-5-5";
  const requestedOutput = typeof body?.max_tokens === "number" ? Math.ceil(body.max_tokens) : 4_096;
  const maxTokens = Math.max(0, Math.min(4_096, requestedOutput));
  const webSearchRequests = requestKind.includes("task") ? 8 : 2;
  const estimatedMicros = anthropicCostMicros({
    model,
    inputTokens: estimatedInputTokens,
    outputTokens: maxTokens,
    cacheWriteTokens: 0,
    cacheReadTokens: 0,
    webSearchRequests,
  });
  // Padding covers token-estimation error and image-resolution variation.
  return Math.ceil(estimatedMicros * 1.5);
}

function countImages(value: unknown): number {
  if (Array.isArray(value)) return value.reduce((count, item) => count + countImages(item), 0);
  if (!value || typeof value !== "object") return 0;
  const object = value as Record<string, unknown>;
  if (object.type === "image") return 1;
  return Object.values(object).reduce((count, item) => count + countImages(item), 0);
}

function countTextCharacters(value: unknown): number {
  if (typeof value === "string") return value.length;
  if (Array.isArray(value)) return value.reduce((count, item) => count + countTextCharacters(item), 0);
  if (!value || typeof value !== "object") return 0;
  const object = value as Record<string, unknown>;
  if (object.type === "image") return 0;
  return Object.entries(object).reduce((count, [key, item]) => {
    if (key === "data" && typeof item === "string") return count;
    return count + countTextCharacters(item);
  }, 0);
}
