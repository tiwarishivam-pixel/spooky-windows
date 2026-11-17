import assert from "node:assert/strict";
import { mock, test } from "node:test";
import { bearer, callWorker, createFakeMailbox, createTestEnv, installFakeFetch, signIn } from "./test-support.ts";

test("sign-out revokes its session and one device can revoke another", async () => {
  const env = createTestEnv();
  const mailbox = createFakeMailbox();
  const fakeFetch = installFakeFetch({ "https://api.resend.com/emails": mailbox.handler });
  try {
    const firstToken = await signIn(env, mailbox, "devices@example.com");
    env.DB.sqlite.prepare("UPDATE sign_in_codes SET sent_at = 0 WHERE email = ?1").run("devices@example.com");
    const secondToken = await signIn(env, mailbox, "devices@example.com");
    const devices = await callWorker(env, "GET", "/account/sessions", { headers: bearer(firstToken) });
    const sessions = (await devices.json() as any).sessions;
    assert.equal(sessions.length, 2);
    const second = sessions.find((session: any) => !session.current);
    assert.ok(second);
    const revokeOther = await callWorker(env, "POST", "/account/sessions/revoke", {
      headers: bearer(firstToken), body: { session_id: second.id },
    });
    assert.deepEqual(await revokeOther.json(), { revoked: true });
    assert.equal((await callWorker(env, "GET", "/account", { headers: bearer(secondToken) })).status, 401);

    const signOut = await callWorker(env, "POST", "/auth/revoke", { headers: bearer(firstToken) });
    assert.deepEqual(await signOut.json(), { revoked: true });
    assert.equal((await callWorker(env, "GET", "/account", { headers: bearer(firstToken) })).status, 401);
  } finally {
    fakeFetch.restore();
  }
});

test("account deletion cancels its Stripe subscription and removes app data", async () => {
  const env = createTestEnv();
  const mailbox = createFakeMailbox();
  const fakeFetch = installFakeFetch({
    "https://api.resend.com/emails": mailbox.handler,
    "https://api.stripe.com/v1/subscriptions/sub_delete": (request) => {
      assert.equal(request.method, "DELETE");
      return Response.json({ id: "sub_delete", status: "canceled" });
    },
  });
  try {
    const token = await signIn(env, mailbox, "delete-me@example.com");
    env.DB.sqlite.prepare("UPDATE users SET stripe_subscription_id = 'sub_delete', stripe_customer_id = 'cus_delete' WHERE email = ?1")
      .run("delete-me@example.com");
    env.DB.sqlite.prepare("INSERT INTO credit_ledger (id, user_id, credit_type, event_type, amount_delta, idempotency_key, created_at) SELECT 'grant-delete', id, 'question', 'grant', 3, 'delete-grant', 1 FROM users WHERE email = ?1")
      .run("delete-me@example.com");
    const response = await callWorker(env, "POST", "/account/delete", { headers: bearer(token), body: {} });
    assert.deepEqual(await response.json(), { deleted: true, billing_records: "retained by Stripe where required" });
    assert.equal(env.DB.sqlite.prepare("SELECT COUNT(*) AS count FROM users WHERE email = ?1").get("delete-me@example.com")?.count, 0);
    assert.equal(env.DB.sqlite.prepare("SELECT COUNT(*) AS count FROM credit_ledger WHERE id = 'grant-delete'").get()?.count, 0);
    assert.equal(env.DB.sqlite.prepare("SELECT COUNT(*) AS count FROM account_sessions WHERE user_id IN (SELECT id FROM users WHERE email = ?1)").get("delete-me@example.com")?.count, 0);
    assert.equal((await callWorker(env, "GET", "/account", { headers: bearer(token) })).status, 401);
  } finally {
    fakeFetch.restore();
  }
});

test("account deletion keeps the account available when Stripe cancellation fails", async () => {
  mock.method(console, "error", () => {});
  const env = createTestEnv();
  const mailbox = createFakeMailbox();
  const fakeFetch = installFakeFetch({
    "https://api.resend.com/emails": mailbox.handler,
    "https://api.stripe.com/v1/subscriptions/sub_unavailable": () => Response.json({ error: { message: "unavailable" } }, { status: 503 }),
  });
  try {
    const token = await signIn(env, mailbox, "keep-me@example.com");
    env.DB.sqlite.prepare("UPDATE users SET stripe_subscription_id = 'sub_unavailable' WHERE email = ?1").run("keep-me@example.com");
    const response = await callWorker(env, "POST", "/account/delete", { headers: bearer(token), body: {} });
    assert.equal(response.status, 503);
    assert.equal(env.DB.sqlite.prepare("SELECT COUNT(*) AS count FROM users WHERE email = ?1").get("keep-me@example.com")?.count, 1);
    assert.equal((await callWorker(env, "GET", "/account", { headers: bearer(token) })).status, 200);
  } finally {
    fakeFetch.restore();
    mock.restoreAll();
  }
});
