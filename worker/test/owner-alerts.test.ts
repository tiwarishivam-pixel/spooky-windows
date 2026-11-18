import assert from "node:assert/strict";
import test from "node:test";
import worker from "../src/index.ts";
import { sendOwnerAlerts } from "../src/owner-alerts.ts";
import { createTestEnv, installFakeFetch, type RecordedRequest } from "./test-support.ts";

test("daily Worker schedule runs the owner alert check", async () => {
  const now = Math.floor(Date.now() / 1000);
  const env = createTestEnv({ ADMIN_EMAILS: "owner@example.com", OPERATIONAL_ERROR_ALERT_COUNT: "1", STRIPE_SECRET_KEY: "" });
  env.DB.sqlite.prepare(
    "INSERT INTO operational_events (id, user_id, provider, event_type, status_code, created_at) VALUES ('scheduled-error', NULL, 'worker', 'unhandled_error', 500, ?1)"
  ).run(now - 1);
  const sent: RecordedRequest[] = [];
  const fakeFetch = installFakeFetch({
    "https://api.resend.com/emails": async (request) => {
      sent.push(request);
      return Response.json({ id: "sent" });
    },
  });
  const scheduledWork: Promise<unknown>[] = [];
  try {
    await worker.scheduled?.({ scheduledTime: now * 1000, cron: "17 4 * * *" }, env, {
      waitUntil: (promise) => scheduledWork.push(Promise.resolve(promise)),
    });
    await Promise.all(scheduledWork);
    assert.equal(sent.length, 1);
    assert.equal(JSON.parse(sent[0].bodyText).to[0], "owner@example.com");
  } finally {
    fakeFetch.restore();
  }
});

test("provider spend threshold emails are deduplicated and do not act as a spend cap", async () => {
  const now = Math.floor(Date.UTC(2026, 2, 15) / 1000);
  const env = createTestEnv({
    ADMIN_EMAILS: "owner@example.com",
    PROVIDER_SPEND_ALERT_THRESHOLDS_USD: "25,50,100",
    RESEND_API_KEY: "resend-key",
    SIGN_IN_EMAIL_FROM: "Spooky <alerts@example.com>",
  });
  env.DB.sqlite.prepare("INSERT INTO users (id, email, created_at, usage_month) VALUES ('usage-user', 'customer@example.com', ?1, '2026-03')").run(now);
  env.DB.sqlite.prepare(
    `INSERT INTO provider_usage_events
      (id, user_id, provider, request_id, usage_kind, cost_micros, usage_status, created_at)
     VALUES ('spend-row', 'usage-user', 'anthropic', 'spend-request', 'tokens', 60000000, 'complete', ?1)`
  ).run(now);
  const fakeFetch = installFakeFetch({ "https://api.resend.com/emails": () => Response.json({ id: "sent" }) });
  try {
    await sendOwnerAlerts(env.DB, env, now);
    assert.equal(fakeFetch.recordedRequests.length, 2);
    const messages = fakeFetch.recordedRequests.map((request) => JSON.parse(request.bodyText));
    assert.deepEqual(messages.map((message) => message.subject), [
      "Spooky provider spend estimate reached $25.00",
      "Spooky provider spend estimate reached $50.00",
    ]);
    assert.match(messages[0].text, /notification only/i);
    assert.match(messages[0].text, /does not impose a monthly dollar cap/i);
    assert.equal(env.DB.sqlite.prepare("SELECT COUNT(*) AS count FROM owner_alerts WHERE status='sent'").get()?.count, 2);

    await sendOwnerAlerts(env.DB, env, now + 60);
    assert.equal(fakeFetch.recordedRequests.length, 2, "the same monthly threshold should not email twice");
  } finally {
    fakeFetch.restore();
  }
});

test("operational error alerts retry delivery and keep alert state content-free", async () => {
  const now = Math.floor(Date.UTC(2026, 2, 15, 12) / 1000);
  const env = createTestEnv({
    ADMIN_EMAILS: "owner@example.com",
    PROVIDER_SPEND_ALERT_THRESHOLDS_USD: "",
    OPERATIONAL_ERROR_ALERT_COUNT: "2",
  });
  env.DB.sqlite.prepare(
    `INSERT INTO operational_events (id, user_id, provider, event_type, status_code, created_at)
     VALUES ('error-1', NULL, 'worker', 'unhandled_error', 500, ?1), ('error-2', NULL, 'anthropic', 'request_failed', 529, ?1)`
  ).run(now - 10);
  let attempts = 0;
  const fakeFetch = installFakeFetch({
    "https://api.resend.com/emails": () => ++attempts === 1
      ? new Response("rejected", { status: 503 })
      : Response.json({ id: "sent" }),
  });
  try {
    await sendOwnerAlerts(env.DB, env, now);
    let alert = env.DB.sqlite.prepare("SELECT status, attempt_count FROM owner_alerts").get() as { status: string; attempt_count: number };
    assert.equal(alert.status, "pending");
    assert.equal(alert.attempt_count, 1);

    await sendOwnerAlerts(env.DB, env, now + 60);
    alert = env.DB.sqlite.prepare("SELECT status, attempt_count FROM owner_alerts").get() as { status: string; attempt_count: number };
    assert.equal(alert.status, "sent");
    assert.equal(alert.attempt_count, 2);
    const body = JSON.parse(fakeFetch.recordedRequests[1].bodyText);
    assert.equal(body.to[0], "owner@example.com");
    assert.match(body.text, /2 provider or Worker errors/);
    assert.doesNotMatch(body.text, /customer@example.com|error-1|error-2/);
  } finally {
    fakeFetch.restore();
  }
});
