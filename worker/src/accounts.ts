/**
 * Accounts: signing in with an emailed 6-digit code, and each user's plan and
 * monthly question credits.
 *
 * Free plan: 30 questions a calendar month (UTC). Pro: fixed question/task credits. One
 * question is one Claude request from the voice pipeline. Pointing checks
 * and the onboarding demo don't use a question, but on the free plan they
 * are capped at a few per question asked, so they can't stand in for questions.
 *
 * Credits are taken with a single UPDATE ... WHERE there is still room, so
 * two questions at the same moment can never both take the last credit.
 */

import type { D1Database, Env } from "./environment.ts";
import { RATE_LIMITS, checkRateLimit } from "./rate-limits.ts";
import { createSessionToken, bytesToHex, constantTimeEqual, hashSessionToken, hmacSha256, SESSION_TOKEN_LIFETIME_SECONDS } from "./session-tokens.ts";
import { SignInEmailNotConfiguredError, deliverSignInCode } from "./sign-in-email.ts";
import { SpookyErrorType, jsonResponse, rateLimitedResponse, spookyErrorResponse } from "./worker-responses.ts";

export const FREE_PLAN_QUESTIONS_PER_MONTH = 30;
// Each question may be followed by a few pointing checks (snapping the pointer onto the right control).
export const HELPER_REQUESTS_PER_QUESTION = 5;
// Before any question is asked: the onboarding demo, and a retry or two of it.
export const HELPER_REQUESTS_ALWAYS_ALLOWED = 3;

const SIGN_IN_CODE_LIFETIME_SECONDS = 10 * 60;
const SIGN_IN_CODE_ATTEMPTS = 5;
const SECONDS_BETWEEN_SIGN_IN_CODES = 30;
const MAXIMUM_EMAIL_LENGTH = 254;

export interface UserRow {
  id: string;
  email: string;
  created_at: number;
  plan: string;
  stripe_customer_id: string | null;
  stripe_subscription_id: string | null;
  stripe_subscription_status: string | null;
  billing_period_start: number | null;
  billing_period_end: number | null;
  cancel_at_period_end: number;
  stripe_price_id: string | null;
  usage_month: string;
  questions_used: number;
  helper_requests_used: number;
}

export interface AccountSummary {
  email: string;
  plan: "free" | "pro";
  questions_used_this_month: number;
  // Null on Pro, which has no monthly limit.
  questions_per_month: number | null;
  questions_left_this_month: number | null;
  usage_resets_at: string;
}

// MARK: - Months

/** "2026-10" for any moment in October 2026, UTC. */
export function usageMonthFor(nowSeconds: number): string {
  return new Date(nowSeconds * 1000).toISOString().slice(0, 7);
}

function startOfNextMonthIso(nowSeconds: number): string {
  const now = new Date(nowSeconds * 1000);
  return new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 1)).toISOString();
}

// MARK: - Users

export async function findUserById(database: D1Database, userId: string): Promise<UserRow | null> {
  return database.prepare("SELECT * FROM users WHERE id = ?1").bind(userId).first<UserRow>();
}

export function describeAccount(user: UserRow, nowSeconds: number): AccountSummary {
  const isPro = user.plan === "pro";
  const questionsUsedThisMonth = user.usage_month === usageMonthFor(nowSeconds) ? user.questions_used : 0;
  return {
    email: user.email,
    plan: isPro ? "pro" : "free",
    questions_used_this_month: questionsUsedThisMonth,
    questions_per_month: isPro ? null : FREE_PLAN_QUESTIONS_PER_MONTH,
    questions_left_this_month: isPro ? null : Math.max(0, FREE_PLAN_QUESTIONS_PER_MONTH - questionsUsedThisMonth),
    usage_resets_at: startOfNextMonthIso(nowSeconds),
  };
}

// MARK: - Question credits

/**
 * Takes one question credit. Returns the user's plan and questions used this
 * month afterwards, or null when a free user has none left (or the user is gone).
 */
export async function consumeQuestion(
  database: D1Database,
  userId: string,
  nowSeconds: number
): Promise<{ plan: string; questions_used: number } | null> {
  // Every expression in SET reads the row as it was before this update.
  return database
    .prepare(
      `UPDATE users SET
         questions_used = CASE WHEN usage_month = ?1 THEN questions_used + 1 ELSE 1 END,
         helper_requests_used = CASE WHEN usage_month = ?1 THEN helper_requests_used ELSE 0 END,
         usage_month = ?1
       WHERE id = ?2 AND (plan = 'pro' OR usage_month != ?1 OR questions_used < ?3)
       RETURNING plan, questions_used`
    )
    .bind(usageMonthFor(nowSeconds), userId, FREE_PLAN_QUESTIONS_PER_MONTH)
    .first<{ plan: string; questions_used: number }>();
}

/** Gives a question back when Claude itself failed, so the user doesn't pay for an error. */
export async function refundQuestion(database: D1Database, userId: string, nowSeconds: number): Promise<void> {
  await database
    .prepare("UPDATE users SET questions_used = questions_used - 1 WHERE id = ?1 AND usage_month = ?2 AND questions_used > 0")
    .bind(userId, usageMonthFor(nowSeconds))
    .run();
}

/** Counts a pointing check or onboarding demo. Returns false when a free user is past the cap. */
export async function consumeHelperRequest(database: D1Database, userId: string, nowSeconds: number): Promise<boolean> {
  const month = usageMonthFor(nowSeconds);
  const ledgerPeriod = `free:${month}`;
  const ledgerUsage = await database
    .prepare(
      `SELECT SUM(CASE WHEN event_type = 'grant' THEN amount_delta ELSE 0 END) AS granted,
              SUM(amount_delta) AS balance
       FROM credit_ledger WHERE user_id = ?1 AND credit_type = 'question' AND period_key = ?2`
    )
    .bind(userId, ledgerPeriod)
    .first<{ granted: number | null; balance: number | null }>();
  const legacyUser = await database.prepare("SELECT questions_used, usage_month FROM users WHERE id = ?1").bind(userId)
    .first<{ questions_used: number; usage_month: string }>();
  const questionsUsed = ledgerUsage?.granted
    ? Math.max(0, ledgerUsage.granted - (ledgerUsage.balance ?? 0))
    : legacyUser?.usage_month === month ? legacyUser.questions_used : 0;
  const helperLimit = questionsUsed * HELPER_REQUESTS_PER_QUESTION + HELPER_REQUESTS_ALWAYS_ALLOWED;
  const updatedRow = await database
    .prepare(
      `UPDATE users SET
         helper_requests_used = CASE WHEN usage_month = ?1 THEN helper_requests_used + 1 ELSE 1 END,
         questions_used = CASE WHEN usage_month = ?1 THEN questions_used ELSE 0 END,
         usage_month = ?1
       WHERE id = ?2 AND (
         plan = 'pro' OR usage_month != ?1 OR helper_requests_used < ?3
       )
       RETURNING plan`
    )
    .bind(month, userId, helperLimit)
    .first<{ plan: string }>();
  return updatedRow !== null;
}

export function outOfQuestionsResponse(message?: string): Response {
  return spookyErrorResponse(
    402,
    SpookyErrorType.outOfQuestions,
    message ?? `You've used all ${FREE_PLAN_QUESTIONS_PER_MONTH} free questions this month. Upgrade to Spooky Pro for more questions.`
  );
}

// MARK: - Signing in

export function normalizeEmail(emailInput: unknown): string | null {
  if (typeof emailInput !== "string") {
    return null;
  }
  const email = emailInput.trim().toLowerCase();
  // A light check: the real test is whether the code arrives.
  if (email.length > MAXIMUM_EMAIL_LENGTH || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return null;
  }
  return email;
}

function generateSignInCode(): string {
  const randomValues = new Uint32Array(1);
  // Rejection sampling, so every one of the million codes is equally likely.
  const largestUnbiasedValue = Math.floor(0x1_0000_0000 / 1_000_000) * 1_000_000;
  do {
    crypto.getRandomValues(randomValues);
  } while (randomValues[0] >= largestUnbiasedValue);
  return String(randomValues[0] % 1_000_000).padStart(6, "0");
}

async function hashSignInCode(signingSecret: string, email: string, code: string): Promise<string> {
  return bytesToHex(await hmacSha256(signingSecret, `sign-in-code:${email}:${code}`));
}

/** POST /auth/start {email}: emails a 6-digit code. Accounts are created when the code is first used. */
export async function handleSignInCodeRequest(
  env: Env,
  requestBody: Record<string, unknown>,
  ipAddress: string,
  nowSeconds: number
): Promise<Response> {
  const email = normalizeEmail(requestBody.email);
  if (!email) {
    return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "That doesn't look like an email address.");
  }

  for (const [rateLimit, subject] of [
    [RATE_LIMITS.signInCodeRequestsPerIp, ipAddress],
    [RATE_LIMITS.signInCodeRequestsPerEmail, email],
  ] as const) {
    const rateLimitResult = await checkRateLimit(env.DB, rateLimit, subject, nowSeconds);
    if (!rateLimitResult.isAllowed) {
      return rateLimitedResponse(rateLimitResult.retryAfterSeconds);
    }
  }

  const previousCode = await env.DB.prepare("SELECT sent_at FROM sign_in_codes WHERE email = ?1")
    .bind(email)
    .first<{ sent_at: number }>();
  if (previousCode && nowSeconds - previousCode.sent_at < SECONDS_BETWEEN_SIGN_IN_CODES) {
    return rateLimitedResponse(SECONDS_BETWEEN_SIGN_IN_CODES - (nowSeconds - previousCode.sent_at));
  }

  const code = generateSignInCode();
  // A new code replaces any earlier one, so only the latest email works.
  await env.DB.prepare(
    `INSERT INTO sign_in_codes (email, code_hash, sent_at, expires_at, attempts_left) VALUES (?1, ?2, ?3, ?4, ?5)
     ON CONFLICT(email) DO UPDATE SET
       code_hash = excluded.code_hash, sent_at = excluded.sent_at,
       expires_at = excluded.expires_at, attempts_left = excluded.attempts_left`
  )
    .bind(
      email,
      await hashSignInCode(env.SESSION_SIGNING_SECRET, email, code),
      nowSeconds,
      nowSeconds + SIGN_IN_CODE_LIFETIME_SECONDS,
      SIGN_IN_CODE_ATTEMPTS
    )
    .run();

  try {
    await deliverSignInCode(env, email, code);
  } catch (error) {
    console.error("[/auth/start] Sign-in email delivery failed", error instanceof Error ? error.name : "unknown");
    await env.DB.prepare("DELETE FROM sign_in_codes WHERE email = ?1").bind(email).run();
    if (error instanceof SignInEmailNotConfiguredError) {
      return spookyErrorResponse(503, SpookyErrorType.notConfigured, "Sign-in emails aren't set up on this server yet.");
    }
    return spookyErrorResponse(502, SpookyErrorType.upstreamFailed, "The sign-in email couldn't be sent. Try again in a minute.");
  }

  return jsonResponse({ sent: true, expires_in_seconds: SIGN_IN_CODE_LIFETIME_SECONDS });
}

/** POST /auth/verify {email, code}: swaps a correct code for a session token. */
export async function handleSignInCodeVerification(
  env: Env,
  requestBody: Record<string, unknown>,
  ipAddress: string,
  nowSeconds: number
): Promise<Response> {
  const email = normalizeEmail(requestBody.email);
  const code = typeof requestBody.code === "string" ? requestBody.code.replace(/\s/g, "") : "";
  if (!email || !/^\d{6}$/.test(code)) {
    return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "Type the 6-digit code from the email.");
  }

  const rateLimitResult = await checkRateLimit(env.DB, RATE_LIMITS.signInAttemptsPerIp, ipAddress, nowSeconds);
  if (!rateLimitResult.isAllowed) {
    return rateLimitedResponse(rateLimitResult.retryAfterSeconds);
  }

  // Every attempt uses one up before the code is compared, so parallel guesses can't get extra tries.
  const storedCode = await env.DB.prepare(
    `UPDATE sign_in_codes SET attempts_left = attempts_left - 1
     WHERE email = ?1 AND attempts_left > 0 AND expires_at > ?2
     RETURNING code_hash, attempts_left`
  )
    .bind(email, nowSeconds)
    .first<{ code_hash: string; attempts_left: number }>();
  if (!storedCode) {
    return spookyErrorResponse(400, SpookyErrorType.signInCodeExpired, "That code has expired. Ask for a new one.");
  }

  const submittedCodeHash = await hashSignInCode(env.SESSION_SIGNING_SECRET, email, code);
  if (!constantTimeEqual(submittedCodeHash, storedCode.code_hash)) {
    if (storedCode.attempts_left === 0) {
      return spookyErrorResponse(400, SpookyErrorType.signInCodeExpired, "That code was wrong too many times. Ask for a new one.");
    }
    return spookyErrorResponse(400, SpookyErrorType.signInCodeWrong, "That code isn't right. Check the email and try again.");
  }

  // Only the request that deletes the code signs in, so a code works once.
  const deletion = await env.DB.prepare("DELETE FROM sign_in_codes WHERE email = ?1 AND code_hash = ?2")
    .bind(email, storedCode.code_hash)
    .run();
  if (deletion.meta.changes !== 1) {
    return spookyErrorResponse(400, SpookyErrorType.signInCodeExpired, "That code was already used. Ask for a new one.");
  }

  await env.DB.prepare(
    "INSERT INTO users (id, email, created_at, usage_month) VALUES (?1, ?2, ?3, ?4) ON CONFLICT(email) DO NOTHING"
  )
    .bind(crypto.randomUUID(), email, nowSeconds, usageMonthFor(nowSeconds))
    .run();
  const user = await env.DB.prepare("SELECT * FROM users WHERE email = ?1").bind(email).first<UserRow>();
  if (!user) {
    throw new Error(`User row missing right after creating it for ${email}`);
  }

  const sessionToken = await createSessionToken(user.id, env.SESSION_SIGNING_SECRET, nowSeconds);
  const sessionId = crypto.randomUUID();
  const deviceLabel = typeof requestBody.device_label === "string"
    ? requestBody.device_label.trim().slice(0, 64) || "Spooky app"
    : "Spooky app";
  await env.DB.prepare(
    "INSERT INTO account_sessions (id, user_id, token_hash, issued_at, expires_at, device_label) VALUES (?1, ?2, ?3, ?4, ?5, ?6)"
  ).bind(sessionId, user.id, await hashSessionToken(sessionToken), nowSeconds, nowSeconds + SESSION_TOKEN_LIFETIME_SECONDS, deviceLabel).run();

  return jsonResponse({
    session_token: sessionToken,
    session_id: sessionId,
    account: describeAccount(user, nowSeconds),
  });
}
