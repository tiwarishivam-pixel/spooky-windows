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
 *                              base_url points at this worker. A question, or the
 *                              start of a task, uses one credit (see claude-requests.ts)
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
  consumeQuestion,
  describeAccount,
  findUserById,
  FREE_PLAN_QUESTIONS_PER_MONTH,
  handleSignInCodeRequest,
  handleSignInCodeVerification,
  outOfQuestionsResponse,
  refundQuestion,
} from "./accounts.ts";
import { findClaudeRequestProblem, parseClaudeRequestKind, usesAQuestion } from "./claude-requests.ts";
import type { Env } from "./environment.ts";
import { RATE_LIMITS, checkRateLimit, deleteExpiredRows } from "./rate-limits.ts";
import type { RateLimit } from "./rate-limits.ts";
import { verifySessionToken } from "./session-tokens.ts";
import {
  StripeRequestError,
  createBillingPortalUrl,
  createProCheckoutUrl,
  handleStripeEvent,
  isBillingConfigured,
  verifyStripeSignature,
} from "./stripe-billing.ts";
import { fetchAssemblyAIToken, forwardToAnthropic, forwardToElevenLabs } from "./upstream-proxies.ts";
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
  "POST /billing/checkout",
  "POST /billing/portal",
]);

interface ExecutionContext {
  waitUntil(promise: Promise<unknown>): void;
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    try {
      return await routeRequest(request, env, url, Math.floor(Date.now() / 1000));
    } catch (error) {
      console.error(`[${url.pathname}] Unhandled error:`, error);
      return spookyErrorResponse(500, SpookyErrorType.upstreamFailed, "Something went wrong on Spooky's server.");
    }
  },

  // Daily (see [triggers] in wrangler.toml): drops old rate limit windows and expired codes.
  async scheduled(_controller: unknown, env: Env, executionContext: ExecutionContext): Promise<void> {
    executionContext.waitUntil(deleteExpiredRows(env.DB, Math.floor(Date.now() / 1000)));
  },
};

async function routeRequest(request: Request, env: Env, url: URL, nowSeconds: number): Promise<Response> {
  const route = `${request.method} ${url.pathname}`;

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
    return new Response("Unauthorized", { status: 401 });
  }
  if (!env.DB || !env.SESSION_SIGNING_SECRET) {
    console.error("Accounts are not set up: bind the D1 database as DB and set the SESSION_SIGNING_SECRET secret.");
    return spookyErrorResponse(503, SpookyErrorType.notConfigured, "Spooky's server isn't set up for accounts yet.");
  }

  const ipAddress = request.headers.get("cf-connecting-ip") ?? "unknown";
  if (route === "POST /auth/start") {
    return handleSignInCodeRequest(env, await readJsonObject(request), ipAddress, nowSeconds);
  }
  if (route === "POST /auth/verify") {
    return handleSignInCodeVerification(env, await readJsonObject(request), ipAddress, nowSeconds);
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
    case "POST /v1/messages":
    case "POST /chat":
      return handleClaudeRequest(request, env, userId, nowSeconds);
    case "POST /tts":
      return handleSpeech(request, url, env, userId, nowSeconds, "");
    case "POST /tts-with-timestamps":
      return handleSpeech(request, url, env, userId, nowSeconds, "/with-timestamps");
    case "POST /transcribe-token":
      return (
        (await rateLimitedResponseIfOver(env, RATE_LIMITS.transcriptionTokensPerUser, userId, nowSeconds)) ??
        fetchAssemblyAIToken(env)
      );
    case "POST /billing/checkout":
    case "POST /billing/portal":
      return handleBilling(route, request, env, userId, nowSeconds);
  }
  return new Response("Not found", { status: 404 });
}

// MARK: - Sessions

async function authenticate(request: Request, env: Env, nowSeconds: number): Promise<string | null> {
  const bearerMatch = /^Bearer\s+(\S+)$/.exec(request.headers.get("authorization") ?? "");
  if (!bearerMatch) {
    return null;
  }
  const claims = await verifySessionToken(bearerMatch[1], env.SESSION_SIGNING_SECRET, nowSeconds);
  return claims?.userId ?? null;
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
  return jsonResponse({ account: describeAccount(user, nowSeconds), can_upgrade: isBillingConfigured(env) });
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

  const isQuestion = usesAQuestion(requestKind);
  const rateLimits = isQuestion
    ? [RATE_LIMITS.questionsPerUser, RATE_LIMITS.questionsPerUserPerDay]
    : [RATE_LIMITS.helperRequestsPerUser];
  // Tasks cost far more than a question to run, so they have limits of their own, on Pro too.
  if (requestKind === "agent-task") {
    rateLimits.push(RATE_LIMITS.agentTasksPerUserPerMonth);
  } else if (requestKind === "agent-step") {
    rateLimits.push(RATE_LIMITS.agentStepsPerUserPerDay);
  }
  for (const rateLimit of rateLimits) {
    const rateLimited = await rateLimitedResponseIfOver(env, rateLimit, userId, nowSeconds);
    if (rateLimited) {
      return rateLimited;
    }
  }

  const creditHeaders: Record<string, string> = {};
  if (isQuestion) {
    const usageAfterQuestion = await consumeQuestion(env.DB, userId, nowSeconds);
    if (!usageAfterQuestion) {
      return (await findUserById(env.DB, userId)) ? outOfQuestionsResponse() : signInRequiredResponse();
    }
    if (usageAfterQuestion.plan !== "pro") {
      creditHeaders["x-spooky-questions-left"] = String(
        Math.max(0, FREE_PLAN_QUESTIONS_PER_MONTH - usageAfterQuestion.questions_used)
      );
    }
  } else if (!(await consumeHelperRequest(env.DB, userId, nowSeconds))) {
    return (await findUserById(env.DB, userId)) ? outOfQuestionsResponse() : signInRequiredResponse();
  }

  let upstreamResponse: Response;
  try {
    upstreamResponse = await forwardToAnthropic(requestBodyText, request.headers, env);
  } catch (error) {
    if (isQuestion) {
      await refundQuestion(env.DB, userId, nowSeconds);
    }
    throw error;
  }
  if (!upstreamResponse.ok && isQuestion) {
    // Claude failed (overloaded, for example); the SDK may retry, and that retry pays instead.
    await refundQuestion(env.DB, userId, nowSeconds);
  }

  const responseHeaders = new Headers(upstreamResponse.headers);
  for (const [headerName, headerValue] of Object.entries(creditHeaders)) {
    responseHeaders.set(headerName, headerValue);
  }
  return new Response(upstreamResponse.body, { status: upstreamResponse.status, headers: responseHeaders });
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
  return forwardToElevenLabs(requestBodyText, url, env, endpointSuffix, voiceId);
}

async function handleBilling(route: string, request: Request, env: Env, userId: string, nowSeconds: number): Promise<Response> {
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
      return jsonResponse({ url: await createProCheckoutUrl(env, user, workerOrigin) });
    }
    if (!user.stripe_customer_id) {
      return spookyErrorResponse(400, SpookyErrorType.invalidRequest, "There's no subscription to manage yet.");
    }
    return jsonResponse({ url: await createBillingPortalUrl(env, user, workerOrigin) });
  } catch (error) {
    if (error instanceof StripeRequestError) {
      console.error(`[${route}]`, error.message);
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
  await handleStripeEvent(env, JSON.parse(payloadText));
  return jsonResponse({ received: true });
}
