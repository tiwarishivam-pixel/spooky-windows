/**
 * Shared test helpers: a D1 stand-in on Node's built-in SQLite (running the
 * real migration, so the tests exercise the real SQL), a fake fetch for the
 * upstream services, and a helper that signs a user in end to end.
 */

import { readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import type { D1Database, D1PreparedStatement, Env } from "../src/environment.ts";
import worker from "../src/index.ts";

const MIGRATION_SQL = ["0001_accounts.sql", "0002_billing_ledger.sql", "0003_admin_audit.sql", "0004_stripe_reconciliation.sql", "0005_operational_events.sql", "0006_system_settings.sql", "0007_provider_usage.sql", "0008_owner_alerts.sql", "0009_provider_cost_budget.sql"]
  .map((migrationFileName) => readFileSync(new URL(`../migrations/${migrationFileName}`, import.meta.url), "utf-8"));

export interface TestDatabase extends D1Database {
  sqlite: DatabaseSync;
}

export function createTestDatabase(): TestDatabase {
  const sqlite = new DatabaseSync(":memory:");
  sqlite.exec("PRAGMA foreign_keys = ON");
  for (const migrationSql of MIGRATION_SQL) {
    sqlite.exec(migrationSql);
  }

  function makeStatement(query: string, boundValues: unknown[]): D1PreparedStatement {
    const sqliteValues = boundValues.map((boundValue) => (boundValue === undefined ? null : boundValue)) as never[];
    return {
      bind: (...values: unknown[]) => makeStatement(query, values),
      // node:sqlite rows have no prototype; D1's are plain objects.
      first: async <RowType>() => {
        const row = sqlite.prepare(query).get(...sqliteValues);
        return row ? ({ ...row } as RowType) : null;
      },
      all: async <RowType>() => ({
        results: sqlite.prepare(query).all(...sqliteValues).map((row) => ({ ...row }) as RowType),
      }),
      run: async () => ({ meta: { changes: Number(sqlite.prepare(query).run(...sqliteValues).changes) } }),
    };
  }

  return { sqlite, prepare: (query: string) => makeStatement(query, []) };
}

export const TEST_STRIPE_PRO_PRICE_ID = "price_test_spooky_pro";
export const TEST_STRIPE_WEBHOOK_SECRET = "whsec_test_secret";

export function createTestEnv(overrides: Partial<Env> = {}): Env & { DB: TestDatabase } {
  return {
    ANTHROPIC_API_KEY: "anthropic-owner-key",
    ELEVENLABS_API_KEY: "elevenlabs-owner-key",
    ELEVENLABS_VOICE_ID: "voice-id",
    ASSEMBLYAI_API_KEY: "assemblyai-owner-key",
    DB: createTestDatabase(),
    SESSION_SIGNING_SECRET: "test-signing-secret",
    RESEND_API_KEY: "resend-key",
    SIGN_IN_EMAIL_FROM: "Spooky <sign-in@example.com>",
    STRIPE_SECRET_KEY: "rk_test_owner",
    STRIPE_WEBHOOK_SECRET: TEST_STRIPE_WEBHOOK_SECRET,
    STRIPE_PRO_PRICE_ID: TEST_STRIPE_PRO_PRICE_ID,
    STRIPE_TAX_ENABLED: "true",
    STRIPE_ALLOWED_COUNTRIES: "US",
    ...overrides,
  } as Env & { DB: TestDatabase };
}

export interface RecordedRequest {
  url: string;
  method: string;
  headers: Headers;
  bodyText: string;
}

type FakeHandler = (recordedRequest: RecordedRequest) => Response | Promise<Response>;

/**
 * Replaces globalThis.fetch for one test. Handlers are matched by URL prefix;
 * a request nobody handles fails the test, so nothing reaches the real internet.
 */
export function installFakeFetch(handlersByUrlPrefix: Record<string, FakeHandler>) {
  const recordedRequests: RecordedRequest[] = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init);
    const recordedRequest = {
      url: request.url,
      method: request.method,
      headers: request.headers,
      bodyText: await request.text(),
    };
    recordedRequests.push(recordedRequest);
    const matchingPrefix = Object.keys(handlersByUrlPrefix).find((urlPrefix) => request.url.startsWith(urlPrefix));
    if (!matchingPrefix) {
      throw new Error(`Unexpected fetch to ${request.url}`);
    }
    return handlersByUrlPrefix[matchingPrefix](recordedRequest);
  }) as typeof fetch;
  return {
    recordedRequests,
    restore: () => {
      globalThis.fetch = originalFetch;
    },
  };
}

/** The fake Resend handler: remembers the last code each address was sent. */
export function createFakeMailbox() {
  const lastCodeByEmail = new Map<string, string>();
  const handler: FakeHandler = (recordedRequest) => {
    const sentEmail = JSON.parse(recordedRequest.bodyText);
    lastCodeByEmail.set(sentEmail.to[0], /(\d{6})/.exec(sentEmail.subject)![1]);
    return Response.json({ id: "email-id" });
  };
  return { lastCodeByEmail, handler };
}

export function claudeStreamResponse(): Response {
  return new Response(
    'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hello."}}\n\n',
    { status: 200, headers: { "content-type": "text/event-stream" } }
  );
}

export async function callWorker(
  env: Env,
  method: string,
  path: string,
  options: { body?: unknown; bodyText?: string; headers?: Record<string, string>; country?: string } = {}
): Promise<Response> {
  const requestHeaders: Record<string, string> = { "cf-connecting-ip": "203.0.113.7", ...options.headers };
  let bodyText = options.bodyText;
  if (options.body !== undefined) {
    bodyText = JSON.stringify(options.body);
    requestHeaders["content-type"] = "application/json";
  }
  const request = new Request(`http://localhost:8787${path}`, { method, headers: requestHeaders, body: bodyText });
  Object.defineProperty(request, "cf", { value: { country: options.country ?? "US" } });
  return worker.fetch(request, env);
}

/** Signs an address in through /auth/start and /auth/verify and returns the session token. */
export async function signIn(env: Env, mailbox: ReturnType<typeof createFakeMailbox>, email: string): Promise<string> {
  const appSecretHeaders: Record<string, string> = env.SPOOKY_APP_SECRET ? { "x-spooky-app-secret": env.SPOOKY_APP_SECRET } : {};
  const startResponse = await callWorker(env, "POST", "/auth/start", { body: { email }, headers: appSecretHeaders });
  if (startResponse.status !== 200) {
    throw new Error(`/auth/start failed: ${startResponse.status} ${await startResponse.text()}`);
  }
  const verifyResponse = await callWorker(env, "POST", "/auth/verify", {
    body: { email, code: mailbox.lastCodeByEmail.get(email.toLowerCase()) },
    headers: appSecretHeaders,
  });
  const verifyBody = (await verifyResponse.json()) as { session_token: string };
  return verifyBody.session_token;
}

export function questionBody(model = "claude-haiku-5-5"): Record<string, unknown> {
  return {
    model,
    max_tokens: 4096,
    stream: true,
    messages: [{ role: "user", content: [{ type: "image", source: {} }, { type: "text", text: "what is this?" }] }],
  };
}

export function bearer(sessionToken: string, requestKind?: string): Record<string, string> {
  const requestHeaders: Record<string, string> = { authorization: `Bearer ${sessionToken}` };
  if (requestKind) {
    requestHeaders["x-spooky-request-kind"] = requestKind;
  }
  return requestHeaders;
}
