import assert from "node:assert/strict";
import test from "node:test";
import { recordProviderUsage } from "../src/provider-usage.ts";
import { bearer, callWorker, createFakeMailbox, createTestEnv, installFakeFetch, signIn } from "./test-support.ts";

test("admin APIs require a signed-in allowlisted owner", async () => {
  const env = createTestEnv({ ADMIN_EMAILS: "owner@example.com", SPOOKY_APP_SECRET: "app-secret" });
  assert.equal((await callWorker(env, "GET", "/admin/api/overview")).status, 401);
  const mailbox = createFakeMailbox();
  const fakeFetch = installFakeFetch({ "https://api.resend.com/emails": mailbox.handler });
  try {
    const userToken = await signIn(env, mailbox, "user@example.com");
    const denied = await callWorker(env, "GET", "/admin/api/overview", { headers: { ...bearer(userToken), "x-spooky-app-secret": "app-secret" } });
    assert.equal(denied.status, 403);

    const ownerToken = await signIn(env, mailbox, "owner@example.com");
    env.DB.sqlite.prepare(
      "INSERT INTO operational_events (id, user_id, provider, event_type, status_code, created_at) VALUES ('op-1', NULL, 'anthropic', 'request_failed', 529, 2000000000)"
    ).run();
    const overview = await callWorker(env, "GET", "/admin/api/overview", { headers: bearer(ownerToken) });
    assert.equal(overview.status, 200);
    assert.equal((await overview.json() as any).users.total_users, 2);
    const overviewBody = await callWorker(env, "GET", "/admin/api/overview", { headers: bearer(ownerToken) }).then((response) => response.json() as Promise<any>);
    assert.equal(overviewBody.operational_failures_24h, 1);
    const userList = await callWorker(env, "GET", "/admin/api/users?q=user%40example.com", { headers: bearer(ownerToken) });
    assert.equal((await userList.json() as any).users[0].email, "user@example.com");
    const events = await callWorker(env, "GET", "/admin/api/events", { headers: bearer(ownerToken) });
    const eventBody = await events.json() as any;
    assert.equal(eventBody.admin_activity.length, 4);
    assert.deepEqual(eventBody.owner_alerts, []);
    assert.deepEqual(eventBody.operational_errors[0], {
      user_id: null, provider: "anthropic", event_type: "request_failed", status_code: 529, created_at: 2000000000,
    });
    const storedAuditRows = env.DB.sqlite.prepare("SELECT COUNT(*) AS count FROM admin_audit_events").get() as { count: number };
    assert.equal(storedAuditRows.count, 4);
  } finally {
    fakeFetch.restore();
  }
});

test("admin sign-in is disabled unless the email is allowlisted", async () => {
  const env = createTestEnv({ ADMIN_EMAILS: "owner@example.com" });
  const denied = await callWorker(env, "POST", "/admin/auth/start", { body: { email: "stranger@example.com" } });
  assert.equal(denied.status, 403);
  const page = await callWorker(env, "GET", "/admin");
  assert.equal(page.status, 200);
  assert.match(await page.text(), /Spooky Admin/);
});

test("admin sees provider cost totals and per-user usage without content", async () => {
  const env = createTestEnv({ ADMIN_EMAILS: "owner@example.com" });
  const mailbox = createFakeMailbox();
  const fakeFetch = installFakeFetch({ "https://api.resend.com/emails": mailbox.handler });
  try {
    const ownerToken = await signIn(env, mailbox, "owner@example.com");
    const customerToken = await signIn(env, mailbox, "customer@example.com");
    const customer = env.DB.sqlite.prepare("SELECT id FROM users WHERE email='customer@example.com'").get() as { id: string };
    const nowSeconds = Math.floor(Date.now() / 1000);
    env.DB.sqlite.prepare("UPDATE users SET plan='pro', billing_period_start=?1, billing_period_end=?2 WHERE id=?3")
      .run(nowSeconds - 86_400, nowSeconds + 29 * 86_400, customer.id);
    await recordProviderUsage(env.DB, {
      userId: customer.id, provider: "anthropic", requestId: "usage-request-1", requestKind: "question",
      model: "claude-haiku-5-5", usageKind: "tokens", inputTokens: 1000, outputTokens: 500,
      costMicros: 350, usageStatus: "complete", nowSeconds,
    });
    env.DB.sqlite.prepare(
      `INSERT INTO provider_cost_reservations
       (id, user_id, period_start, provider, request_id, reserved_cost_micros, status, created_at, updated_at)
       VALUES ('budget-reservation-1', ?1, ?2, 'elevenlabs', 'budget-request-1', 3000, 'reserved', ?3, ?3)`
    ).run(customer.id, nowSeconds - 86_400, nowSeconds);

    const overview = await callWorker(env, "GET", "/admin/api/overview", { headers: bearer(ownerToken) }).then((response) => response.json() as Promise<any>);
    assert.equal(overview.provider_cost_this_month_usd, 0.00035);
    const detail = await callWorker(env, "GET", `/admin/api/users/${customer.id}`, { headers: bearer(ownerToken) }).then((response) => response.json() as Promise<any>);
    assert.equal(detail.provider_cost_current_cycle_usd.anthropic, 0.00035);
    assert.deepEqual(detail.provider_budget_current_cycle, {
      limit_usd: 10,
      used_usd: 0,
      reserved_usd: 0.003,
      remaining_usd: 9.997,
    });
    assert.equal(detail.estimated_current_cycle_plan_price_usd, 19);
    assert.equal(detail.estimated_current_cycle_contribution_before_fees_tax_and_infrastructure_usd, 18.99965);
    assert.equal(detail.provider_usage[0].request_kind, "question");
    assert.equal("prompt" in detail.provider_usage[0], false);
    const events = await callWorker(env, "GET", "/admin/api/events", { headers: bearer(ownerToken) }).then((response) => response.json() as Promise<any>);
    assert.equal(events.provider_usage_this_month[0].cost_micros, 350);
  } finally {
    fakeFetch.restore();
  }
});

test("owner can pause and resume Claude requests without consuming customer credits", async () => {
  const env = createTestEnv({ ADMIN_EMAILS: "owner@example.com" });
  const mailbox = createFakeMailbox();
  const fakeFetch = installFakeFetch({ "https://api.resend.com/emails": mailbox.handler });
  try {
    const ownerToken = await signIn(env, mailbox, "owner@example.com");
    const customerToken = await signIn(env, mailbox, "customer@example.com");
    const ledgerRowsBefore = env.DB.sqlite.prepare("SELECT COUNT(*) AS count FROM credit_ledger").get()?.count;
    const paused = await callWorker(env, "POST", "/admin/api/requests/pause", {
      headers: bearer(ownerToken), body: { paused: true },
    });
    assert.deepEqual(await paused.json(), { paused: true });

    const request = await callWorker(env, "POST", "/v1/messages", {
      headers: bearer(customerToken), body: {},
    });
    assert.equal(request.status, 503);
    const error = await request.json() as any;
    assert.equal(error.error.type, "spooky_service_paused");
    assert.match(error.error.message, /credits were not used/);
    assert.equal(env.DB.sqlite.prepare("SELECT COUNT(*) AS count FROM credit_ledger").get()?.count, ledgerRowsBefore);

    const resumed = await callWorker(env, "POST", "/admin/api/requests/pause", {
      headers: bearer(ownerToken), body: { paused: false },
    });
    assert.deepEqual(await resumed.json(), { paused: false });
    const overview = await callWorker(env, "GET", "/admin/api/overview", { headers: bearer(ownerToken) });
    assert.equal((await overview.json() as any).claude_requests_paused, false);
  } finally {
    fakeFetch.restore();
  }
});
