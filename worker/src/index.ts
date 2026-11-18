/**
 * Spooky Proxy Worker
 *
 * Proxies requests to Claude, ElevenLabs and AssemblyAI so the app never
 * ships with raw API keys, and keeps Spooky's accounts: sign-in by emailed
 * code, monthly question credits, and the Pro plan through Stripe.
 *
 * Routes the app calls (all need a session token, except signing in):
 *   POST /auth/start         {email} → emails a 6-digit sign-in code
 *   POST /auth/verify        {email, code} → {session_token, account}
 *   GET  /account            → plan and questions left this month
 *   POST /v1/messages        → Anthropic Messages API (streaming). This is the
 *                              path the official Anthropic SDK calls when its
 *                              base_url points at this worker. Questions and task
 *                              starts use separate credit allowances.
 *   POST /chat               → same as /v1/messages (kept from the macOS version)
 *   POST /tts                → ElevenLabs TTS API (query string such as
 *                              ?output_format=pcm_22050 is forwarded)
 *   POST /tts-with-timestamps → ElevenLabs TTS with per-character timings, which
 *                              the app uses to time its on-screen drawings
 *   POST /transcribe-token   → short-lived AssemblyAI streaming token
 *   POST /billing/checkout   → {url} of a Stripe Checkout page for Pro
 *   POST /billing/portal     → {url} of the Stripe Customer Portal (cancel, change card)
 *
 * Routes for Stripe and the browser (no app secret, no session):
 *   POST /stripe/webhook     → subscription events; keeps each user's plan current
 *   GET  /checkout/success, /checkout/cancelled, /billing/return → short pages
 *
 * Optional SPOOKY_APP_SECRET: when set, app requests must send a matching
 * x-spooky-app-secret header, on top of the session token.
 */

import {
  consumeHelperRequest,
  describeAccount,
  findUserById,
  FREE_PLAN_QUESTIONS_PER_MONTH,
  handleSignInCodeRequest,
  handleSignInCodeVerification,
  outOfQuestionsResponse,
} from "./accounts.ts";
import { findClaudeRequestProblem, parseClaudeRequestKind } from "./claude-requests.ts";
import {
  ensureFreeQuestionGrant,
  reserveCredits,
  refundCreditReservation,
  commitCreditReservation,
  getCreditBalance,
  getCreditsSpentToday,
  recordTaskStep,
} from "./credit-ledger.ts";
import type { Env } from "./environment.ts";
import { ADMIN_PAGE, areClaudeRequestsPaused, getAdminEvents, getAdminOverview, getAdminUserDetails, isAdminEmail, recordAdminAction, recordOperationalEvent, searchAdminUsers, setClaudeRequestsPaused } from "./admin-dashboard.ts";
import { RATE_LIMITS, checkRateLimit, deleteExpiredRows } from "./rate-limits.ts";
import type { RateLimit } from "./rate-limits.ts";
import { hashSessionToken, verifySessionToken } from "./session-tokens.ts";
import {
  StripeRequestError,
  createBillingPortalUrl,
  createProCheckoutUrl,
  handleStripeEvent,
  isBillingConfigured,
  isCheckoutConfigured,
  allowedCheckoutCountries,
  reconcileStripeSubscriptions,
  cancelStripeSubscription,
  verifyStripeSignature,
} from "./stripe-billing.ts";
import { fetchAssemblyAIToken, forwardToAnthropic, forwardToElevenLabs } from "./upstream-proxies.ts";
import { assemblyAICostMicros, elevenLabsCostMicros, recordProviderUsage, trackAnthropicUsageStream } from "./provider-usage.ts";
import { estimateAnthropicReservationMicros, estimateAssemblyAIReservationMicros, estimateElevenLabsReservationMicros, proProviderBudgetMicros, releaseProviderCost, reserveProviderCost, settleProviderCost } from "./provider-budget.ts";
import { sendOwnerAlerts } from "./owner-alerts.ts";
import {
  SpookyErrorType,
  htmlPageResponse,
  jsonResponse,
  rateLimitedResponse,
  spookyErrorResponse,
} from "./worker-responses.ts";

// Spoken pieces are a few sentences; anything much longer isn't Spooky talking.
const MAXIMUM_SPEECH_TEXT_LENGTH = 2000;
const ALLOWED_SPEECH_MODELS = new Set(["eleven_flash_v2_5"]);
// The panel's voice list (AVAILABLE_VOICES in spooky/core/app_configuration.py).
const ALLOWED_VOICE_IDS = new Set([
  "cgSgspJ2msm6clMCkdW9",
  "bIHbv24MWmeRgasZH58o",
  "SAz9YHcvj6GT2YYXdXww",
  "iP95p4xoKVk53GoZ742B",
  "EXAVITQu4vr4xnSDxMaL",
  "Xb7hH8MSUJpSbSDYk0k2",
  "onwK4e9ZLuTAKqWW03F9",
]);

const ROUTES_NEEDING_A_SESSION = new Set([
  "GET /account",
  "POST /v1/messages",
  "POST /chat",
  "POST /tts",
  "POST /tts-with-timestamps",
  "POST /transcribe-token",
  "POST /usage/assemblyai",
  "POST /billing/checkout",
  "POST /billing/portal",
  "GET /admin/api/overview",
  "GET /admin/api/events",
  "GET /admin/api/users",
  "POST /admin/api/requests/pause",
  "GET /account/sessions",
  "POST /account/sessions/revoke",
  "POST /account/sessions/revoke-others",
  "POST /account/delete",
  "POST /tasks/status",
  "POST /auth/revoke",
  "POST /admin/auth/revoke",
]);

interface ExecutionContext {
  waitUntil(promise: Promise<unknown>): void;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    const nowSeconds = Math.floor(Date.now() / 1000);
    try {
      return await routeRequest(request, env, url, nowSeconds);
    } catch (error) {
      console.error(`[${url.pathname}] Unhandled Worker error (${error instanceof Error ? error.name : "unknown"})`);
      const provider = url.pathname.startsWith("/v1/messages") || url.pathname === "/chat"
        ? "anthropic"
        : url.pathname.startsWith("/tts")
          ? "elevenlabs"
          : url.pathname === "/transcribe-token"
            ? "assemblyai"
            : "worker";
      await recordOperationalEvent(env.DB, null, provider, "unhandled_error", 500, nowSeconds);
      return spookyErrorResponse(500, SpookyErrorType.upstreamFailed, "Something went wrong on Spooky's server.");
    }
  },

  // Daily (see [triggers] in wrangler.toml): drops old rate limit windows and expired codes.
  async scheduled(_controller: unknown, env: Env, executionContext: ExecutionContext): Promise<void> {
    const nowSeconds = Math.floor(Date.now() / 1000);
    executionContext.waitUntil(Promise.all([
      deleteExpiredRows(env.DB, nowSeconds),
      isBillingConfigured(env) ? reconcileStripeSubscriptions(env, nowSeconds) : Promise.resolve({ checked: 0, failed: 0 }),
      sendOwnerAlerts(env.DB, env, nowSeconds),
    ]));
  },
};

async function routeRequest(request: Request, env: Env, url: URL, nowSeconds: number): Promise<Response> {
  const route = `${request.method} ${url.pathname}`;

  if (route === "GET /admin") {
    return new Response(ADMIN_PAGE, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store", "x-content-type-options": "nosniff" } });
  }

  switch (route) {
    case "GET /checkout/success":
      // Only a page: the plan changes when Stripe's webhook confirms the payment.
      return htmlPageResponse(
        "You're on Spooky Pro",
        "Thanks! Go back to Spooky and keep asking. Pro shows up in the panel within a few seconds."
      );
    case "GET /checkout/cancelled":
      return htmlPageResponse("No charge made", "You're still on the free plan. You can upgrade any time from the Spooky panel.");
    case "GET /billing/return":
      return htmlPageResponse("All set", "You can close this tab and go back to Spooky.");
    case "POST /stripe/webhook":
      return handleStripeWebhook(request, env, nowSeconds);
  }

  if (env.SPOOKY_APP_SECRET && request.headers.get("x-spooky-app-secret") !== env.SPOOKY_APP_SECRET) {
    if (!route.startsWith("POST /admin/auth/") && !route.startsWith("GET /admin/api/")) {
      return new Response("Unauthorized", { status: 401 });
    }
  }
  if (!env.DB || !env.SESSION_SIGNING_SECRET) {
    console.error("Accounts are not set up: bind the D1 database as DB and set the SESSION_SIGNING_SECRET secret.");
    return spookyErrorResponse(503, SpookyErrorType.notConfigured, "Spooky's server isn't set up for accounts yet.");
  }

  if (route === "POST /admin/auth/start" || route === "POST /admin/auth/verify") {
    const body = await readJsonObject(request);
    const email = typeof body.email === "string" ? body.email.trim().toLowerCase() : "";
    if (!isAdminEmail(email, env.ADMIN_EMAILS)) {
      return spookyErrorResponse(403, SpookyErrorType.signInRequired, "This email isn't approved for admin access.");
    }
    if (route.endsWith("/start")) {
      return handleSignInCodeRequest(env, body, request.headers.get("cf-connecting-ip") ?? "unknown", nowSeconds);
    }
    return handleAdminSignInVerification(env, body, nowSeconds);
  }

  if (route.startsWith("GET /admin/api/") || route === "POST /admin/api/requests/pause") {
    const adminUserId = await authenticate(request, env, nowSeconds);
    if (!adminUserId) return signInRequiredResponse();
    const admin = await findUserById(env.DB, adminUserId);
    if (!admin || !isAdminEmail(admin.email, env.ADMIN_EMAILS)) {
      return spookyErrorResponse(403, SpookyErrorType.signInRequired, "Admin access is not enabled for this account.");
    }
    if (route === "GET /admin/api/overview") {
      await recordAdminAction(env.DB, adminUserId, "view_overview", nowSeconds);
      return jsonResponse(await getAdminOverview(env.DB, nowSeconds));
    }
    if (route === "GET /admin/api/events") {
      await recordAdminAction(env.DB, adminUserId, "view_events", nowSeconds);
      return jsonResponse(await getAdminEvents(env.DB, 100, nowSeconds));
    }
    if (route === "GET /admin/api/users") {
      await recordAdminAction(env.DB, adminUserId, "search_users", nowSeconds);
      return jsonResponse({ users: await searchAdminUsers(env.DB, url.searchParams.get("q") ?? "") });
    }
    if (route === "POST /admin/api/requests/pause") {
      const body = await readJsonObject(request);
      if (typeof body.paused !== "boolean") {
        return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "The paused setting must be true or false.");
      }
      await setClaudeRequestsPaused(env.DB, adminUserId, body.paused, nowSeconds);
      await recordAdminAction(env.DB, adminUserId, body.paused ? "pause_claude_requests" : "resume_claude_requests", nowSeconds);
      return jsonResponse({ paused: body.paused });
    }
    const userMatch = /^\/admin\/api\/users\/([^/]+)$/.exec(url.pathname);
    if (userMatch) {
      const targetUserId = decodeURIComponent(userMatch[1]);
      await recordAdminAction(env.DB, adminUserId, "view_user", nowSeconds, targetUserId);
      const details = await getAdminUserDetails(env.DB, targetUserId, nowSeconds, proProviderBudgetMicros(env));
      return details ? jsonResponse(details) : spookyErrorResponse(404, SpookyErrorType.invalidRequest, "User not found.");
    }
  }

  if (route === "POST /admin/auth/revoke") {
    const adminUserId = await authenticate(request, env, nowSeconds);
    if (!adminUserId) return signInRequiredResponse();
    const admin = await findUserById(env.DB, adminUserId);
    if (!admin || !isAdminEmail(admin.email, env.ADMIN_EMAILS)) {
      return spookyErrorResponse(403, SpookyErrorType.signInRequired, "Admin access is not enabled for this account.");
    }
    await revokeCurrentSession(request, env);
    return jsonResponse({ revoked: true });
  }

  const ipAddress = request.headers.get("cf-connecting-ip") ?? "unknown";
  if (route === "POST /auth/start") {
    return handleSignInCodeRequest(env, await readJsonObject(request), ipAddress, nowSeconds);
  }
  if (route === "POST /auth/verify") {
    const verified = await handleSignInCodeVerification(env, await readJsonObject(request), ipAddress, nowSeconds);
    if (!verified.ok) return verified;
    const responseBody = await verified.json() as { account?: { email?: string }; [key: string]: unknown };
    const email = responseBody.account?.email;
    if (email) {
      const user = await env.DB.prepare("SELECT id FROM users WHERE email = ?1").bind(email).first<{ id: string }>();
      if (user) {
        const accountResponse = await handleAccount(env, user.id, nowSeconds);
        if (accountResponse.ok) {
          const enriched = await accountResponse.json() as { account?: unknown };
          if (enriched.account) responseBody.account = enriched.account as { email?: string };
        }
      }
    }
    return jsonResponse(responseBody);
  }

  if (!ROUTES_NEEDING_A_SESSION.has(route)) {
    if (request.method !== "POST") {
      return new Response("Method not allowed", { status: 405 });
    }
    return new Response("Not found", { status: 404 });
  }

  const userId = await authenticate(request, env, nowSeconds);
  if (!userId) {
    return signInRequiredResponse();
  }

  switch (route) {
    case "GET /account":
      return handleAccount(env, userId, nowSeconds);
    case "GET /account/sessions":
      return listAccountSessions(request, env, userId, nowSeconds);
    case "POST /account/sessions/revoke":
      return revokeAccountSession(request, env, userId, await readJsonObject(request));
    case "POST /account/sessions/revoke-others":
      return revokeOtherAccountSessions(request, env, userId, nowSeconds);
    case "POST /account/delete":
      return deleteAccount(request, env, userId, nowSeconds);
    case "POST /tasks/status":
      return reportTaskStatus(env, userId, await readJsonObject(request), nowSeconds);
    case "POST /usage/assemblyai":
      return reportAssemblyAIUsage(env, userId, await readJsonObject(request), nowSeconds);
    case "POST /auth/revoke":
      await revokeCurrentSession(request, env);
      return jsonResponse({ revoked: true });
    case "POST /v1/messages":
    case "POST /chat":
      if (await areClaudeRequestsPaused(env.DB)) {
        return spookyErrorResponse(503, SpookyErrorType.servicePaused, "Spooky has temporarily paused new Claude requests. Your credits were not used. Please try again later.");
      }
      return handleClaudeRequest(request, env, userId, nowSeconds);
    case "POST /tts":
      return handleSpeech(request, url, env, userId, nowSeconds, "");
    case "POST /tts-with-timestamps":
      return handleSpeech(request, url, env, userId, nowSeconds, "/with-timestamps");
    case "POST /transcribe-token":
      {
        const rateLimited = await rateLimitedResponseIfOver(env, RATE_LIMITS.transcriptionTokensPerUser, userId, nowSeconds);
        if (rateLimited) return rateLimited;
        const periodStart = await activeProBudgetPeriod(env, userId, nowSeconds);
        const usageSessionId = crypto.randomUUID();
        const reserved = periodStart === null || await reserveProviderCost(env.DB, env, {
          userId, periodStart, provider: "assemblyai", requestId: usageSessionId,
          estimatedCostMicros: estimateAssemblyAIReservationMicros(), nowSeconds,
        });
        if (!reserved) return providerAllowanceExhaustedResponse();
        let tokenResponse: Response;
        try {
          tokenResponse = await fetchAssemblyAIToken(env);
        } catch (error) {
          if (periodStart !== null) await releaseProviderCost(env.DB, { userId, provider: "assemblyai", requestId: usageSessionId, nowSeconds });
          throw error;
        }
        const response = await tokenResponse;
        if (!response.ok) await recordOperationalEvent(env.DB, userId, "assemblyai", "request_failed", response.status, nowSeconds);
        if (!response.ok) {
          if (periodStart !== null) await releaseProviderCost(env.DB, { userId, provider: "assemblyai", requestId: usageSessionId, nowSeconds });
          return response;
        }
        const tokenPayload = await response.json() as Record<string, unknown>;
        if (typeof tokenPayload.token !== "string" || tokenPayload.token.length === 0) {
          if (periodStart !== null) await releaseProviderCost(env.DB, { userId, provider: "assemblyai", requestId: usageSessionId, nowSeconds });
          return spookyErrorResponse(502, SpookyErrorType.upstreamFailed, "The transcription provider returned an invalid session token.");
        }
        await env.DB.prepare("INSERT INTO provider_usage_sessions (id, user_id, issued_at) VALUES (?1, ?2, ?3)")
          .bind(usageSessionId, userId, nowSeconds).run();
        return jsonResponse({ ...tokenPayload, usage_session_id: usageSessionId });
      }
    case "POST /billing/checkout":
    case "POST /billing/portal":
      return handleBilling(route, request, env, userId, nowSeconds);
  }
  return new Response("Not found", { status: 404 });
}

async function reportTaskStatus(env: Env, userId: string, body: Record<string, unknown>, nowSeconds: number): Promise<Response> {
  const taskId = typeof body.task_id === "string" ? body.task_id : "";
  const status = body.status;
  if (!taskId || taskId.length > 128 || !["completed", "paused", "cancelled", "failed"].includes(String(status))) {
    return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "A task ID and valid task status are required.");
  }
  const finishedAt = status === "paused" ? null : nowSeconds;
  const updated = await env.DB.prepare(
    `UPDATE paid_tasks SET status = ?3, updated_at = ?4, finished_at = ?5
     WHERE id = ?1 AND user_id = ?2 AND status IN ('active', 'paused') RETURNING id`
  ).bind(taskId, userId, status, nowSeconds, finishedAt).first<{ id: string }>();
  if (!updated) {
    return spookyErrorResponse(404, SpookyErrorType.invalidRequest, "That task is no longer active.");
  }
  return jsonResponse({ updated: true });
}

async function activeProBudgetPeriod(env: Env, userId: string, nowSeconds: number): Promise<number | null> {
  const user = await findUserById(env.DB, userId);
  if (user?.plan !== "pro" || !user.billing_period_start || !user.billing_period_end || user.billing_period_end <= nowSeconds) {
    return null;
  }
  return user.billing_period_start;
}

function providerAllowanceExhaustedResponse(): Response {
  return outOfQuestionsResponse("Your included Spooky usage for this billing period is used. It will be available again when your plan renews.");
}

async function reportAssemblyAIUsage(env: Env, userId: string, body: Record<string, unknown>, nowSeconds: number): Promise<Response> {
  const usageSessionId = typeof body.usage_session_id === "string" ? body.usage_session_id : "";
  const durationSeconds = body.session_duration_seconds;
  if (!usageSessionId || usageSessionId.length > 64 || typeof durationSeconds !== "number" ||
      !Number.isFinite(durationSeconds) || durationSeconds <= 0 || durationSeconds > 10_800) {
    return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "A valid transcription session ID and duration are required.");
  }
  const session = await env.DB.prepare(
    `SELECT id, issued_at, reported_at, duration_seconds FROM provider_usage_sessions WHERE id = ?1 AND user_id = ?2`
  ).bind(usageSessionId, userId).first<{ id: string; issued_at: number; reported_at: number | null; duration_seconds: number | null }>();
  if (!session) return spookyErrorResponse(404, SpookyErrorType.invalidRequest, "That transcription usage session was not found.");
  const elapsedSinceToken = Math.max(0, nowSeconds - session.issued_at);
  if (durationSeconds > Math.min(10_800, elapsedSinceToken + 10)) {
    return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "That transcription duration is longer than the token's elapsed time.");
  }
  const billedSeconds = Math.max(1, Math.round(durationSeconds));
  if (session.reported_at !== null) {
    return session.duration_seconds === billedSeconds
      ? jsonResponse({ recorded: true })
      : spookyErrorResponse(409, SpookyErrorType.invalidRequest, "That transcription session was already reported.");
  }
  const costMicros = assemblyAICostMicros(durationSeconds);
  const recorded = await recordProviderUsage(env.DB, {
    userId,
    provider: "assemblyai",
    requestId: usageSessionId,
    requestKind: "transcription",
    model: "u3-rt-pro",
    usageKind: "seconds",
    quantity: billedSeconds,
    costMicros,
    usageStatus: "complete",
    nowSeconds,
  });
  if (!recorded) return spookyErrorResponse(503, SpookyErrorType.upstreamFailed, "Transcription usage could not be recorded; please retry.");
  await settleProviderCost(env.DB, { userId, provider: "assemblyai", requestId: usageSessionId, actualCostMicros: costMicros, nowSeconds });
  await env.DB.prepare(
    `UPDATE provider_usage_sessions SET reported_at = ?3, duration_seconds = ?4, cost_micros = ?5
     WHERE id = ?1 AND user_id = ?2 AND reported_at IS NULL`
  ).bind(usageSessionId, userId, nowSeconds, billedSeconds, costMicros).run();
  return jsonResponse({ recorded: true });
}

async function handleAdminSignInVerification(env: Env, body: Record<string, unknown>, nowSeconds: number): Promise<Response> {
  const verified = await handleSignInCodeVerification(env, body, "admin-dashboard", nowSeconds);
  if (!verified.ok) return verified;
  const responseBody = await verified.json() as { session_token?: string; account?: { email?: string } };
  if (!responseBody.account?.email || !isAdminEmail(responseBody.account.email, env.ADMIN_EMAILS)) {
    return spookyErrorResponse(403, SpookyErrorType.signInRequired, "This email isn't approved for admin access.");
  }
  return jsonResponse(responseBody);
}

// MARK: - Sessions

async function authenticate(request: Request, env: Env, nowSeconds: number): Promise<string | null> {
  const bearerMatch = /^Bearer\s+(\S+)$/.exec(request.headers.get("authorization") ?? "");
  if (!bearerMatch) {
    return null;
  }
  const claims = await verifySessionToken(bearerMatch[1], env.SESSION_SIGNING_SECRET, nowSeconds);
  if (!claims) return null;
  const activeSession = await env.DB.prepare(
    `SELECT id FROM account_sessions WHERE user_id = ?1 AND token_hash = ?2
      AND revoked_at IS NULL AND expires_at > ?3`
  ).bind(claims.userId, await hashSessionToken(bearerMatch[1]), nowSeconds).first<{ id: string }>();
  return activeSession ? claims.userId : null;
}

function getBearerToken(request: Request): string | null {
  return /^Bearer\s+(\S+)$/.exec(request.headers.get("authorization") ?? "")?.[1] ?? null;
}

async function revokeCurrentSession(request: Request, env: Env): Promise<void> {
  const token = getBearerToken(request);
  if (!token) return;
  await env.DB.prepare("UPDATE account_sessions SET revoked_at = ?1 WHERE token_hash = ?2 AND revoked_at IS NULL")
    .bind(Math.floor(Date.now() / 1000), await hashSessionToken(token)).run();
}

async function listAccountSessions(request: Request, env: Env, userId: string, nowSeconds: number): Promise<Response> {
  const token = getBearerToken(request);
  if (!token) return signInRequiredResponse();
  const tokenHash = await hashSessionToken(token);
  const sessions = await env.DB.prepare(
    `SELECT id, device_label, issued_at, expires_at, CASE WHEN token_hash = ?2 THEN 1 ELSE 0 END AS current
     FROM account_sessions WHERE user_id = ?1 AND revoked_at IS NULL AND expires_at > ?3 ORDER BY issued_at DESC`
  ).bind(userId, tokenHash, nowSeconds).all();
  return jsonResponse({ sessions: sessions.results });
}

async function revokeAccountSession(request: Request, env: Env, userId: string, body: Record<string, unknown>): Promise<Response> {
  const sessionId = typeof body.session_id === "string" ? body.session_id : "";
  if (!sessionId) return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "Choose a device session to revoke.");
  const token = getBearerToken(request);
  if (token) {
    const current = await env.DB.prepare("SELECT id FROM account_sessions WHERE token_hash = ?1").bind(await hashSessionToken(token)).first<{ id: string }>();
    if (current?.id === sessionId) return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "Use Sign out to revoke this device.");
  }
  const result = await env.DB.prepare(
    "UPDATE account_sessions SET revoked_at = ?1 WHERE id = ?2 AND user_id = ?3 AND revoked_at IS NULL"
  ).bind(Math.floor(Date.now() / 1000), sessionId, userId).run();
  return jsonResponse({ revoked: result.meta.changes === 1 });
}

async function revokeOtherAccountSessions(request: Request, env: Env, userId: string, nowSeconds: number): Promise<Response> {
  const token = getBearerToken(request);
  if (!token) return signInRequiredResponse();
  const result = await env.DB.prepare(
    `UPDATE account_sessions SET revoked_at = ?1 WHERE user_id = ?2 AND revoked_at IS NULL
      AND token_hash != ?3`
  ).bind(nowSeconds, userId, await hashSessionToken(token)).run();
  return jsonResponse({ revoked_count: result.meta.changes });
}

async function deleteAccount(request: Request, env: Env, userId: string, nowSeconds: number): Promise<Response> {
  const user = await findUserById(env.DB, userId);
  if (!user) return signInRequiredResponse();
  if (user.stripe_subscription_id) {
    try {
      await cancelStripeSubscription(env, user.stripe_subscription_id);
    } catch (error) {
      if (error instanceof StripeRequestError) {
        console.error("[account/delete] Stripe subscription cancellation failed", error.status);
        return spookyErrorResponse(503, SpookyErrorType.upstreamFailed, "We couldn't cancel your subscription yet. Your account is still active; try again shortly or contact support.");
      }
      throw error;
    }
  }
  const token = getBearerToken(request);
  if (token) {
    await env.DB.prepare("UPDATE account_sessions SET revoked_at = ?1 WHERE user_id = ?2 AND revoked_at IS NULL")
      .bind(nowSeconds, userId).run();
  }
  await env.DB.prepare("UPDATE admin_audit_events SET target_user_id = NULL WHERE target_user_id = ?1").bind(userId).run();
  await env.DB.prepare("DELETE FROM sign_in_codes WHERE email = ?1").bind(user.email).run();
  await env.DB.prepare("DELETE FROM rate_limit_windows WHERE bucket = ?1").bind(`sign-in-code-email:${user.email}`).run();
  await env.DB.prepare("DELETE FROM rate_limit_windows WHERE bucket LIKE ?1").bind(`%:${userId}`).run();
  await env.DB.prepare("DELETE FROM users WHERE id = ?1").bind(userId).run();
  return jsonResponse({ deleted: true, billing_records: "retained by Stripe where required" });
}

function signInRequiredResponse(): Response {
  return spookyErrorResponse(401, SpookyErrorType.signInRequired, "Sign in to Spooky from the tray icon to keep asking.");
}

async function rateLimitedResponseIfOver(
  env: Env,
  rateLimit: RateLimit,
  subject: string,
  nowSeconds: number
): Promise<Response | null> {
  const rateLimitResult = await checkRateLimit(env.DB, rateLimit, subject, nowSeconds);
  return rateLimitResult.isAllowed ? null : rateLimitedResponse(rateLimitResult.retryAfterSeconds);
}

async function readJsonObject(request: Request): Promise<Record<string, unknown>> {
  try {
    const parsedBody = await request.json();
    return parsedBody && typeof parsedBody === "object" ? (parsedBody as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

// MARK: - Routes

async function handleAccount(env: Env, userId: string, nowSeconds: number): Promise<Response> {
  const rateLimited = await rateLimitedResponseIfOver(env, RATE_LIMITS.accountRequestsPerUser, userId, nowSeconds);
  if (rateLimited) {
    return rateLimited;
  }
  const user = await findUserById(env.DB, userId);
  if (!user) {
    return signInRequiredResponse();
  }
  const isPro = user.plan === "pro";
  const periodKey = isPro
    ? user.billing_period_start && user.billing_period_end && user.billing_period_end > nowSeconds
      ? `pro:${user.billing_period_start}`
      : null
    : await ensureFreeQuestionGrant(env.DB, userId, FREE_PLAN_QUESTIONS_PER_MONTH, nowSeconds);
  const periodStart = Math.floor(nowSeconds / 86_400) * 86_400;
  const dailyResetAt = new Date((periodStart + 86_400) * 1000).toISOString();
  const summary = describeAccount(user, nowSeconds);
  if (!periodKey) {
    return jsonResponse({
      account: { ...summary, questions_per_month: 150, questions_left_this_month: 0, subscription_status: user.stripe_subscription_status,
        cancel_at_period_end: Boolean(user.cancel_at_period_end), daily_reset_at: dailyResetAt, renewal_at: null,
        question_credits_left_today: 0, question_credits_per_day: 20, task_credits_left: 0, task_credits_per_month: 5,
        task_credits_left_today: 0, task_credits_per_day: 1 },
      can_upgrade: isCheckoutConfigured(env),
    });
  }
  const [questionBalance, taskBalance, questionCreditsUsedToday, taskCreditsUsedToday] = await Promise.all([
    getCreditBalance(env.DB, userId, "question", periodKey, nowSeconds),
    getCreditBalance(env.DB, userId, "task", periodKey, nowSeconds),
    getCreditsSpentToday(env.DB, userId, "question", nowSeconds),
    getCreditsSpentToday(env.DB, userId, "task", nowSeconds),
  ]);
  const questionAllowance = isPro ? 150 : FREE_PLAN_QUESTIONS_PER_MONTH;
  const questionDailyAllowance = isPro ? 20 : 5;
  return jsonResponse({
    account: {
      ...summary,
      questions_used_this_month: questionAllowance - questionBalance,
      questions_per_month: questionAllowance,
      questions_left_this_month: questionBalance,
      usage_resets_at: isPro && user.billing_period_end
        ? new Date(user.billing_period_end * 1000).toISOString()
        : summary.usage_resets_at,
      subscription_status: user.stripe_subscription_status,
      cancel_at_period_end: Boolean(user.cancel_at_period_end),
      daily_reset_at: dailyResetAt,
      renewal_at: user.billing_period_end ? new Date(user.billing_period_end * 1000).toISOString() : null,
      question_credits_left_today: Math.max(0, questionDailyAllowance - questionCreditsUsedToday),
      question_credits_per_day: questionDailyAllowance,
      task_credits_left: taskBalance,
      task_credits_per_month: isPro ? 5 : 0,
      task_credits_left_today: Math.max(0, (isPro ? 1 : 0) - taskCreditsUsedToday),
      task_credits_per_day: isPro ? 1 : 0,
    },
    can_upgrade: isCheckoutConfigured(env),
  });
}

async function handleClaudeRequest(request: Request, env: Env, userId: string, nowSeconds: number): Promise<Response> {
  const requestKind = parseClaudeRequestKind(request.headers.get("x-spooky-request-kind"));
  if (!requestKind) {
    return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "Unknown x-spooky-request-kind.");
  }
  const requestBodyText = await request.text();
  const requestProblem = findClaudeRequestProblem(requestBodyText, requestKind);
  if (requestProblem) {
    return spookyErrorResponse(400, SpookyErrorType.invalidRequest, requestProblem);
  }
  const requestId = requestIdForAttempt(request);

  const isQuestion = requestKind === "question";
  const rateLimits = isQuestion
    ? [RATE_LIMITS.questionsPerUser, RATE_LIMITS.questionsPerUserPerDay]
    : [RATE_LIMITS.helperRequestsPerUser];
  // Tasks cost far more than a question to run, so they have limits of their own, on Pro too.
  if (requestKind === "agent-task" || requestKind === "walkthrough-task") {
    rateLimits.push(RATE_LIMITS.agentTasksPerUserPerMonth);
  } else if (requestKind === "agent-step" || requestKind === "walkthrough-step") {
    rateLimits.push(RATE_LIMITS.agentStepsPerUserPerDay);
  }
  for (const rateLimit of rateLimits) {
    const rateLimited = await rateLimitedResponseIfOver(env, rateLimit, userId, nowSeconds);
    if (rateLimited) {
      return rateLimited;
    }
  }

  const creditHeaders: Record<string, string> = {};
  let questionCreditReservation: { requestId: string; creditType: "question" } | null = null;
  let taskCreditReservation: { requestId: string; taskId: string } | null = null;
  let taskStep: { taskId: string } | null = null;
  if (isQuestion) {
    const user = await findUserById(env.DB, userId);
    if (!user) {
      return signInRequiredResponse();
    }
    const requestPayload = JSON.parse(requestBodyText) as { model?: string };
    const model = requestPayload.model;
    const requestedModelChoice = request.headers.get("x-spooky-model-choice");
    if (requestedModelChoice && !["auto", "claude-haiku-5-5", "claude-sonnet-5-5"].includes(requestedModelChoice)) {
      return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "That question model choice isn't available.");
    }
    if (
      (requestedModelChoice === "claude-haiku-5-5" && model !== "claude-haiku-5-5") ||
      (requestedModelChoice === "claude-sonnet-5-5" && model !== "claude-sonnet-5-5")
    ) {
      return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "The selected model doesn't match this request.");
    }
    if (user.plan !== "pro" && model !== "claude-haiku-5-5") {
      return spookyErrorResponse(403, SpookyErrorType.invalidRequest, "Free accounts can use Haiku. Upgrade to Pro to choose another model.");
    }
    const isPro = user.plan === "pro";
    const credits = isPro && requestedModelChoice
      ? requestedModelChoice === "claude-haiku-5-5" ? 1 : 3
      : model === "claude-haiku-5-5" ? 1 : 3;
    const periodKey = isPro
      ? user.billing_period_start && user.billing_period_end && user.billing_period_end > nowSeconds
        ? `pro:${user.billing_period_start}`
        : null
      : await ensureFreeQuestionGrant(env.DB, userId, FREE_PLAN_QUESTIONS_PER_MONTH, nowSeconds);
    if (!periodKey) {
      return outOfQuestionsResponse("Your paid credit period is not active yet. Refresh your account status and try again.");
    }
    const reservation = await reserveCredits(env.DB, {
      userId,
      creditType: "question",
      credits,
      periodKey,
      requestId,
      requestKind,
      dailyLimit: isPro ? 20 : 5,
      nowSeconds,
    });
    if (!reservation.reserved) {
      return outOfQuestionsResponse(isPro
        ? "You've used your available question credits for this period or today. Your daily limit resets at midnight UTC; monthly credits return at renewal."
        : "You've used your free question credits for this month or today. Free questions reset at midnight UTC each month, with a limit of 5 per day.");
    }
    questionCreditReservation = { requestId, creditType: "question" };
    creditHeaders["x-spooky-credits-left"] = String(reservation.balance);
    if (!isPro) {
      creditHeaders["x-spooky-questions-left"] = String(reservation.balance);
    }
  } else if (requestKind === "agent-task" || requestKind === "walkthrough-task") {
    const user = await findUserById(env.DB, userId);
    if (!user || user.plan !== "pro") {
      return outOfQuestionsResponse("Tasks are available with Pro. Upgrade to start a task.");
    }
    if (!user.billing_period_start || !user.billing_period_end || user.billing_period_end <= nowSeconds) {
      return outOfQuestionsResponse("Your paid credit period is not active yet. Refresh your account status and try again.");
    }
    const taskId = request.headers.get("x-spooky-task-id");
    if (!taskId || taskId.length > 128) {
      return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "A task needs a task ID.");
    }
    const requestedTaskKind = requestKind === "walkthrough-task" ? "walkthrough" : request.headers.get("x-spooky-task-kind");
    const taskKind = requestedTaskKind === "computer_use" || requestedTaskKind === "background_agent" || requestedTaskKind === "walkthrough"
      ? requestedTaskKind
      : null;
    if (!taskKind) {
      return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "That task type isn't supported.");
    }
    const existingTask = await env.DB.prepare("SELECT id FROM paid_tasks WHERE id = ?1")
      .bind(taskId)
      .first<{ id: string }>();
    if (existingTask) {
      return spookyErrorResponse(409, SpookyErrorType.invalidRequest, "This task has already started. Continue it from the app.");
    }
    const periodKey = `pro:${user.billing_period_start}`;
    const reservation = await reserveCredits(env.DB, {
      userId,
      creditType: "task",
      credits: 1,
      periodKey,
      requestId,
      requestKind,
      taskId,
      dailyLimit: 1,
      nowSeconds,
    });
    if (!reservation.reserved) {
      return outOfQuestionsResponse("You've used today's task credit or all five task credits in this billing period.");
    }
    await env.DB.prepare(
      `INSERT INTO paid_tasks (id, user_id, task_kind, period_key, status, maximum_steps, created_at, updated_at)
       VALUES (?1, ?2, ?3, ?4, 'active', 10, ?5, ?5)
       ON CONFLICT(id) DO NOTHING`
    ).bind(taskId, userId, taskKind, periodKey, nowSeconds).run();
    taskCreditReservation = { requestId, taskId };
    creditHeaders["x-spooky-task-credits-left"] = String(reservation.balance);
  } else if (requestKind === "agent-step" || requestKind === "walkthrough-step") {
    const taskId = request.headers.get("x-spooky-task-id");
    if (!taskId) {
      return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "A task step needs its task ID.");
    }
    const task = await env.DB.prepare(
      `UPDATE paid_tasks SET updated_at = ?3
       WHERE id = ?1 AND user_id = ?2 AND status = 'active' AND steps_used < maximum_steps
         AND EXISTS (SELECT 1 FROM users WHERE id = ?2 AND plan = 'pro')
       RETURNING id`
    ).bind(taskId, userId, nowSeconds).first<{ id: string }>();
    if (!task) {
      return outOfQuestionsResponse("This task reached its 10-step limit or is no longer active. Its progress is saved; start a new task to continue.");
    }
    taskStep = { taskId };
  } else if (!(await consumeHelperRequest(env.DB, userId, nowSeconds))) {
    return (await findUserById(env.DB, userId)) ? outOfQuestionsResponse() : signInRequiredResponse();
  }

  const proPeriodStart = await activeProBudgetPeriod(env, userId, nowSeconds);
  let providerBudgetReserved = false;
  if (proPeriodStart !== null) {
    providerBudgetReserved = await reserveProviderCost(env.DB, env, {
      userId,
      periodStart: proPeriodStart,
      provider: "anthropic",
      requestId,
      estimatedCostMicros: estimateAnthropicReservationMicros(requestBodyText, requestKind),
      nowSeconds,
    });
    if (!providerBudgetReserved) {
      if (questionCreditReservation) {
        await refundCreditReservation(env.DB, questionCreditReservation.requestId, "question", nowSeconds, "included-usage-limit");
      }
      if (taskCreditReservation) {
        await refundCreditReservation(env.DB, taskCreditReservation.requestId, "task", nowSeconds, "included-usage-limit");
        await env.DB.prepare("DELETE FROM paid_tasks WHERE id = ?1 AND user_id = ?2 AND steps_used = 0")
          .bind(taskCreditReservation.taskId, userId).run();
      }
      return providerAllowanceExhaustedResponse();
    }
  }

  let upstreamResponse: Response;
  try {
    upstreamResponse = await forwardToAnthropic(requestBodyText, request.headers, env);
  } catch (error) {
    if (providerBudgetReserved) await releaseProviderCost(env.DB, { userId, provider: "anthropic", requestId, nowSeconds });
    await recordOperationalEvent(env.DB, userId, "anthropic", "request_failed", 0, nowSeconds);
    if (questionCreditReservation) {
      await refundCreditReservation(env.DB, questionCreditReservation.requestId, "question", nowSeconds, "provider-request-failed");
    }
    if (taskCreditReservation) {
      await refundCreditReservation(env.DB, taskCreditReservation.requestId, "task", nowSeconds, "provider-request-failed");
      await env.DB.prepare("DELETE FROM paid_tasks WHERE id = ?1 AND user_id = ?2 AND steps_used = 0")
        .bind(taskCreditReservation.taskId, userId).run();
    }
    throw error;
  }
  if (!upstreamResponse.ok) {
    await recordOperationalEvent(env.DB, userId, "anthropic", "request_failed", upstreamResponse.status, nowSeconds);
    if (providerBudgetReserved) await releaseProviderCost(env.DB, { userId, provider: "anthropic", requestId, nowSeconds });
  }
  if (!upstreamResponse.ok && questionCreditReservation) {
    // Claude failed (overloaded, for example); the SDK may retry, and that retry pays instead.
    await refundCreditReservation(env.DB, questionCreditReservation.requestId, "question", nowSeconds, "provider-request-failed");
  }
  if (!upstreamResponse.ok && taskCreditReservation) {
    await refundCreditReservation(env.DB, taskCreditReservation.requestId, "task", nowSeconds, "provider-request-failed");
    await env.DB.prepare("DELETE FROM paid_tasks WHERE id = ?1 AND user_id = ?2 AND steps_used = 0")
      .bind(taskCreditReservation.taskId, userId).run();
  }

  const responseHeaders = new Headers(upstreamResponse.headers);
  for (const [headerName, headerValue] of Object.entries(creditHeaders)) {
    responseHeaders.set(headerName, headerValue);
  }
  const meteredBody = upstreamResponse.ok
    ? trackAnthropicUsageStream(upstreamResponse.body, env.DB, userId, requestId, requestKind, nowSeconds,
      providerBudgetReserved ? (actualCostMicros) => settleProviderCost(env.DB, { userId, provider: "anthropic", requestId, actualCostMicros, nowSeconds }) : undefined)
    : upstreamResponse.body;
  const responseBody = upstreamResponse.ok && (questionCreditReservation || taskCreditReservation || taskStep)
    ? creditLifecycleStream(
        meteredBody,
        env,
        userId,
        questionCreditReservation?.requestId ?? taskCreditReservation?.requestId ?? requestId,
        questionCreditReservation ? "question" : taskCreditReservation ? "task" : null,
        taskCreditReservation?.taskId ?? taskStep?.taskId ?? null,
        requestKind,
        nowSeconds
      )
    : meteredBody;
  return new Response(responseBody, { status: upstreamResponse.status, headers: responseHeaders });
}

/** Distinguishes automatic SDK retries while keeping replay of one attempt idempotent. */
function requestIdForAttempt(request: Request): string {
  const baseId = request.headers.get("x-spooky-request-id") || crypto.randomUUID();
  const retryCount = request.headers.get("x-stainless-retry-count");
  return retryCount && /^\d{1,3}$/.test(retryCount) && retryCount !== "0"
    ? `${baseId}:retry:${retryCount}`
    : baseId;
}

/** Charge questions on answer text and tasks on their first answer/action; refund if none starts. */
function creditLifecycleStream(
  source: ReadableStream<Uint8Array> | null,
  env: Env,
  userId: string,
  requestId: string,
  reservationType: "question" | "task" | null,
  taskId: string | null,
  requestKind: string,
  nowSeconds: number
): ReadableStream<Uint8Array> | null {
  if (!source) return source;
  const reader = source.getReader();
  const decoder = new TextDecoder();
  let pending = "";
  let committed = false;
  let settled = false;
  const settleRefund = async (reason: string) => {
    if (!settled && !committed) {
      settled = true;
      if (reservationType) {
        await refundCreditReservation(env.DB, requestId, reservationType, nowSeconds, reason);
      }
      if (reservationType === "task" && taskId) {
        await env.DB.prepare("DELETE FROM paid_tasks WHERE id = ?1 AND user_id = ?2 AND steps_used = 0")
          .bind(taskId, userId).run();
      }
    }
  };
  return new ReadableStream<Uint8Array>({
    async pull(controller) {
      try {
        const result = await reader.read();
        if (result.done) {
          if (!committed) await settleRefund("stream-ended-before-answer");
          controller.close();
          return;
        }
        pending += decoder.decode(result.value, { stream: true });
        const events = pending.split(/\r?\n\r?\n/);
        pending = events.pop() ?? "";
        const eventData = events.flatMap((event) => event.split(/\r?\n/)
          .filter((line) => line.startsWith("data:"))
          .flatMap((line) => {
            try {
              return [JSON.parse(line.slice(5).trim())];
            } catch {
              return [];
            }
          }));
        const hasAnswerText = eventData.some((parsed) =>
          parsed?.type === "content_block_delta" && parsed?.delta?.type === "text_delta" && parsed?.delta?.text
        );
        const hasTaskStep = eventData.some((parsed) =>
          (parsed?.type === "content_block_delta" && parsed?.delta?.type === "text_delta" && parsed?.delta?.text) ||
          (parsed?.type === "content_block_start" &&
            ["tool_use", "server_tool_use"].includes(parsed?.content_block?.type))
        );
        const shouldSettle = reservationType === "question"
          ? hasAnswerText
          : reservationType === "task" || taskId !== null
            ? hasTaskStep
            : false;
        if (!committed && shouldSettle) {
          if (reservationType) {
            committed = await commitCreditReservation(env.DB, requestId, reservationType, nowSeconds);
          }
          if (taskId) {
            const stepRecorded = reservationType === "task"
              ? committed
              : await recordTaskStep(env.DB, userId, taskId, requestId, requestKind, nowSeconds);
            if (stepRecorded) {
              await env.DB.prepare(
                `UPDATE paid_tasks SET steps_used = steps_used + 1,
                   status = CASE WHEN steps_used + 1 >= maximum_steps THEN 'paused' ELSE status END,
                   updated_at = ?2
                 WHERE id = ?1 AND user_id = ?3 AND status = 'active' AND steps_used < maximum_steps`
              ).bind(taskId, nowSeconds, userId).run();
            }
          }
          committed = true;
          settled = true;
        }
        controller.enqueue(result.value);
      } catch (error) {
        await recordOperationalEvent(env.DB, userId, "anthropic", "request_failed", 0, nowSeconds);
        await settleRefund("stream-failed-before-answer");
        controller.error(error);
      }
    },
    async cancel(reason) {
      await reader.cancel(reason);
      await settleRefund("client-cancelled-before-answer");
    },
  });
}

async function handleSpeech(
  request: Request,
  url: URL,
  env: Env,
  userId: string,
  nowSeconds: number,
  endpointSuffix: string
): Promise<Response> {
  // Speech needs a session but no credit: the "you're out of questions" line is spoken too.
  const rateLimited = await rateLimitedResponseIfOver(env, RATE_LIMITS.speechRequestsPerUser, userId, nowSeconds);
  if (rateLimited) {
    return rateLimited;
  }
  const requestBodyText = await request.text();
  let speechRequest: { text?: unknown; model_id?: unknown };
  try {
    speechRequest = JSON.parse(requestBodyText);
  } catch {
    return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "The request body isn't valid JSON.");
  }
  if (typeof speechRequest?.text !== "string" || speechRequest.text.length > MAXIMUM_SPEECH_TEXT_LENGTH) {
    return spookyErrorResponse(
      400,
      SpookyErrorType.invalidRequest,
      `Speech text must be at most ${MAXIMUM_SPEECH_TEXT_LENGTH} characters.`
    );
  }
  if (speechRequest.model_id !== undefined && !ALLOWED_SPEECH_MODELS.has(String(speechRequest.model_id))) {
    return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "That voice model isn't available through Spooky.");
  }
  // Only voices the app offers, so nobody spends the owner's plan on an expensive library voice.
  const requestedVoiceId = request.headers.get("x-spooky-voice-id");
  const voiceId = requestedVoiceId && ALLOWED_VOICE_IDS.has(requestedVoiceId) ? requestedVoiceId : env.ELEVENLABS_VOICE_ID;
  const requestId = requestIdForAttempt(request);
  const proPeriodStart = await activeProBudgetPeriod(env, userId, nowSeconds);
  let providerBudgetReserved = false;
  if (proPeriodStart !== null) {
    providerBudgetReserved = await reserveProviderCost(env.DB, env, {
      userId, periodStart: proPeriodStart, provider: "elevenlabs", requestId,
      estimatedCostMicros: estimateElevenLabsReservationMicros(Array.from(speechRequest.text).length), nowSeconds,
    });
    if (!providerBudgetReserved) return providerAllowanceExhaustedResponse();
  }
  try {
    const response = await forwardToElevenLabs(requestBodyText, url, env, endpointSuffix, voiceId);
    if (!response.ok) {
      if (providerBudgetReserved) await releaseProviderCost(env.DB, { userId, provider: "elevenlabs", requestId, nowSeconds });
      await recordOperationalEvent(env.DB, userId, "elevenlabs", "request_failed", response.status, nowSeconds);
    } else {
      const characters = Array.from(speechRequest.text).length;
      const costMicros = elevenLabsCostMicros(characters);
      await recordProviderUsage(env.DB, {
        userId,
        provider: "elevenlabs",
        requestId,
        requestKind: "speech",
        model: String(speechRequest.model_id ?? "eleven_flash_v2_5"),
        usageKind: "characters",
        quantity: characters,
        costMicros,
        usageStatus: "complete",
        nowSeconds,
      });
      if (providerBudgetReserved) await settleProviderCost(env.DB, { userId, provider: "elevenlabs", requestId, actualCostMicros: costMicros, nowSeconds });
    }
    return response;
  } catch (error) {
    if (providerBudgetReserved) await releaseProviderCost(env.DB, { userId, provider: "elevenlabs", requestId, nowSeconds });
    await recordOperationalEvent(env.DB, userId, "elevenlabs", "request_failed", 0, nowSeconds);
    throw error;
  }
}

async function handleBilling(route: string, request: Request, env: Env, userId: string, nowSeconds: number): Promise<Response> {
  if (route === "POST /billing/checkout" && !isCheckoutConfigured(env)) {
    return spookyErrorResponse(503, SpookyErrorType.notConfigured, "Upgrading is unavailable until Stripe Tax and approved checkout countries are configured.");
  }
  if (!isBillingConfigured(env)) {
    return spookyErrorResponse(503, SpookyErrorType.notConfigured, "Upgrading isn't set up on this server yet.");
  }
  const rateLimited = await rateLimitedResponseIfOver(env, RATE_LIMITS.billingRequestsPerUser, userId, nowSeconds);
  if (rateLimited) {
    return rateLimited;
  }
  const user = await findUserById(env.DB, userId);
  if (!user) {
    return signInRequiredResponse();
  }

  // Stripe sends the browser back to this worker, at whatever address the app reached it on.
  const workerOrigin = new URL(request.url).origin;
  try {
    if (route === "POST /billing/checkout") {
      if (user.plan === "pro") {
        return spookyErrorResponse(409, SpookyErrorType.alreadyPro, "You're already on Spooky Pro.");
      }
      const sourceCountry = (request as Request & { cf?: { country?: string } }).cf?.country?.toUpperCase();
      if (!sourceCountry || !allowedCheckoutCountries(env).has(sourceCountry)) {
        return spookyErrorResponse(403, SpookyErrorType.invalidRequest, "Spooky Pro checkout isn't available from your current country.");
      }
      return jsonResponse({ url: await createProCheckoutUrl(env, user, workerOrigin) });
    }
    if (!user.stripe_customer_id) {
      return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "There's no subscription to manage yet.");
    }
    return jsonResponse({ url: await createBillingPortalUrl(env, user, workerOrigin) });
  } catch (error) {
    if (error instanceof StripeRequestError) {
      console.error(`[${route}] Stripe request failed`, error.status);
      return spookyErrorResponse(502, SpookyErrorType.upstreamFailed, "Stripe didn't answer. Try again in a minute.");
    }
    throw error;
  }
}

async function handleStripeWebhook(request: Request, env: Env, nowSeconds: number): Promise<Response> {
  if (!env.STRIPE_WEBHOOK_SECRET || !isBillingConfigured(env) || !env.DB) {
    console.error("[/stripe/webhook] Stripe is not set up: STRIPE_SECRET_KEY, STRIPE_PRO_PRICE_ID and STRIPE_WEBHOOK_SECRET");
    return spookyErrorResponse(503, SpookyErrorType.notConfigured, "Stripe isn't set up on this server.");
  }
  // The signature covers the exact bytes Stripe sent, so read the body as text before parsing it.
  const payloadText = await request.text();
  const isGenuine = await verifyStripeSignature(
    payloadText,
    request.headers.get("stripe-signature"),
    env.STRIPE_WEBHOOK_SECRET,
    nowSeconds
  );
  if (!isGenuine) {
    return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "Invalid Stripe signature.");
  }
  // A failure here returns 500 (see fetch above), so Stripe retries the event later.
  let event: { id?: unknown; type?: unknown; data?: { object?: unknown } };
  try {
    event = JSON.parse(payloadText);
  } catch {
    return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "Invalid Stripe event payload.");
  }
  if (typeof event.id !== "string" || typeof event.type !== "string" || !event.data?.object) {
    return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "Invalid Stripe event payload.");
  }
  const existing = await env.DB.prepare("SELECT processing_status FROM stripe_webhook_events WHERE event_id = ?1")
    .bind(event.id).first<{ processing_status: string }>();
  if (existing?.processing_status === "processed") return jsonResponse({ received: true, duplicate: true });
  await env.DB.prepare(
    `INSERT INTO stripe_webhook_events (event_id, event_type, received_at, processing_status, attempt_count)
     VALUES (?1, ?2, ?3, 'received', 1)
     ON CONFLICT(event_id) DO UPDATE SET attempt_count = attempt_count + 1, processing_status = 'received'`
  ).bind(event.id, event.type, nowSeconds).run();
  try {
    await handleStripeEvent(env, event as { type: string; data: { object: any } }, nowSeconds);
    await env.DB.prepare(
      "UPDATE stripe_webhook_events SET processing_status = 'processed', processed_at = ?2, last_error = NULL WHERE event_id = ?1"
    ).bind(event.id, nowSeconds).run();
  } catch (error) {
    // Keep only the error class, not provider response text or user content.
    await env.DB.prepare(
      "UPDATE stripe_webhook_events SET processing_status = 'failed', last_error = ?2 WHERE event_id = ?1"
    ).bind(event.id, error instanceof StripeRequestError ? `stripe-${error.status}` : "worker-error").run();
    throw error;
  }
  return jsonResponse({ received: true });
}
