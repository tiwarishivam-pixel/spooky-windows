import assert from "node:assert/strict";
import { afterEach, mock, test } from "node:test";
import { bytesToHex, hmacSha256 } from "../src/session-tokens.ts";
import { STRIPE_API_VERSION, reconcileStripeSubscriptions, verifyStripeSignature } from "../src/stripe-billing.ts";
import {
  TEST_STRIPE_PRO_PRICE_ID,
  TEST_STRIPE_WEBHOOK_SECRET,
  bearer,
  callWorker,
  createFakeMailbox,
  createTestEnv,
  installFakeFetch,
  signIn,
} from "./test-support.ts";

let fakeFetch: ReturnType<typeof installFakeFetch> | null = null;

afterEach(() => {
  fakeFetch?.restore();
  fakeFetch = null;
  mock.restoreAll();
});

/** What the fake Stripe API returns for GET /v1/subscriptions/{id}. */
const subscriptionsById = new Map<string, Record<string, unknown>>();

function fakeSubscription(subscriptionId: string, customerId: string, status: string, priceId = TEST_STRIPE_PRO_PRICE_ID) {
  const subscription = {
    id: subscriptionId,
    object: "subscription",
    customer: customerId,
    status,
    current_period_start: 1_800_000_000,
    current_period_end: 1_802_592_000,
    cancel_at_period_end: false,
    items: { data: [{ price: { id: priceId }, current_period_start: 1_800_000_000, current_period_end: 1_802_592_000 }] },
  };
  subscriptionsById.set(subscriptionId, subscription);
  return subscription;
}

async function setUpSignedInUser(envOverrides = {}) {
  subscriptionsById.clear();
  const env = createTestEnv(envOverrides);
  const mailbox = createFakeMailbox();
  let customerCount = 0;
  fakeFetch = installFakeFetch({
    "https://api.resend.com/emails": mailbox.handler,
    "https://api.stripe.com/v1/customers": () => Response.json({ id: `cus_test_${++customerCount}` }),
    "https://api.stripe.com/v1/checkout/sessions": () =>
      Response.json({ id: "cs_test_1", url: "https://checkout.stripe.com/c/pay/cs_test_1" }),
    "https://api.stripe.com/v1/billing_portal/sessions": () =>
      Response.json({ id: "bps_test_1", url: "https://billing.stripe.com/p/session/test_1" }),
    "https://api.stripe.com/v1/subscriptions/": (recordedRequest) => {
      const subscription = subscriptionsById.get(decodeURIComponent(recordedRequest.url.split("/").pop()!));
      return subscription ? Response.json(subscription) : Response.json({ error: { message: "No such subscription" } }, { status: 404 });
    },
  });
  mock.method(console, "log", () => {});
  const sessionToken = await signIn(env, mailbox, "buyer@example.com");
  return { env, sessionToken };
}

function stripeRequests(pathPrefix: string) {
  return fakeFetch!.recordedRequests.filter((recordedRequest) =>
    recordedRequest.url.startsWith(`https://api.stripe.com${pathPrefix}`)
  );
}

function userPlan(env: ReturnType<typeof createTestEnv>) {
  return { ...env.DB.sqlite.prepare("SELECT plan, stripe_customer_id, stripe_subscription_id FROM users").get() } as {
    plan: string;
    stripe_customer_id: string | null;
    stripe_subscription_id: string | null;
  };
}

async function sendWebhook(env: ReturnType<typeof createTestEnv>, stripeEvent: unknown, signingSecret = TEST_STRIPE_WEBHOOK_SECRET) {
  const payloadText = JSON.stringify(stripeEvent);
  const timestamp = Math.floor(Date.now() / 1000);
  const signature = bytesToHex(await hmacSha256(signingSecret, `${timestamp}.${payloadText}`));
  return callWorker(env, "POST", "/stripe/webhook", {
    bodyText: payloadText,
    headers: { "stripe-signature": `t=${timestamp},v1=${signature}`, "content-type": "application/json" },
  });
}

test("Stripe signatures are checked, including their age", async () => {
  const payloadText = '{"id":"evt_1"}';
  const timestamp = 1_790_000_000;
  const signature = bytesToHex(await hmacSha256("whsec_x", `${timestamp}.${payloadText}`));
  const header = `t=${timestamp},v1=${signature}`;
  assert.equal(await verifyStripeSignature(payloadText, header, "whsec_x", timestamp + 10), true);
  assert.equal(await verifyStripeSignature(payloadText, `t=${timestamp},v1=00${signature.slice(2)}`, "whsec_x", timestamp), false);
  assert.equal(await verifyStripeSignature(payloadText, header, "whsec_other", timestamp), false);
  assert.equal(await verifyStripeSignature('{"id":"evt_2"}', header, "whsec_x", timestamp), false);
  assert.equal(await verifyStripeSignature(payloadText, header, "whsec_x", timestamp + 301), false);
  assert.equal(await verifyStripeSignature(payloadText, null, "whsec_x", timestamp), false);
  // Several v1 signatures appear while Stripe rolls the secret: any one may match.
  assert.equal(await verifyStripeSignature(payloadText, `t=${timestamp},v1=bad,v1=${signature}`, "whsec_x", timestamp), true);
});

test("Upgrade makes one Stripe customer and a subscription Checkout for the Pro price", async () => {
  const { env, sessionToken } = await setUpSignedInUser();

  const checkoutResponse = await callWorker(env, "POST", "/billing/checkout", { headers: bearer(sessionToken) });
  assert.equal(checkoutResponse.status, 200);
  assert.deepEqual(await checkoutResponse.json(), { url: "https://checkout.stripe.com/c/pay/cs_test_1" });
  await callWorker(env, "POST", "/billing/checkout", { headers: bearer(sessionToken) });

  const customerRequests = stripeRequests("/v1/customers");
  assert.equal(customerRequests.length, 1);
  assert.equal(customerRequests[0].headers.get("authorization"), "Bearer rk_test_owner");
  assert.equal(customerRequests[0].headers.get("stripe-version"), STRIPE_API_VERSION);
  assert.match(customerRequests[0].headers.get("idempotency-key")!, /^spooky-customer-/);
  assert.equal(new URLSearchParams(customerRequests[0].bodyText).get("email"), "buyer@example.com");

  const checkoutFields = new URLSearchParams(stripeRequests("/v1/checkout/sessions")[1].bodyText);
  assert.equal(checkoutFields.get("mode"), "subscription");
  assert.equal(checkoutFields.get("customer"), "cus_test_1");
  assert.equal(checkoutFields.get("line_items[0][price]"), TEST_STRIPE_PRO_PRICE_ID);
  assert.equal(checkoutFields.get("automatic_tax[enabled]"), "true");
  assert.equal(checkoutFields.get("billing_address_collection"), "auto");
  const userRow = env.DB.sqlite.prepare("SELECT id FROM users").get() as { id: string };
  assert.equal(checkoutFields.get("client_reference_id"), userRow.id);
  assert.equal(checkoutFields.get("success_url"), "http://localhost:8787/checkout/success?session_id={CHECKOUT_SESSION_ID}");
  assert.equal(checkoutFields.has("payment_method_types"), false);
  assert.equal(userPlan(env).stripe_customer_id, "cus_test_1");
});

test("the webhook makes a paying user Pro, and cancelling makes them free again", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  await callWorker(env, "POST", "/billing/checkout", { headers: bearer(sessionToken) });

  fakeSubscription("sub_test_1", "cus_test_1", "active");
  const completed = await sendWebhook(env, {
    id: "evt_1",
    type: "checkout.session.completed",
    data: { object: { mode: "subscription", customer: "cus_test_1", subscription: "sub_test_1", client_reference_id: "x" } },
  });
  assert.equal(completed.status, 200);
  assert.deepEqual(userPlan(env), { plan: "pro", stripe_customer_id: "cus_test_1", stripe_subscription_id: "sub_test_1" });

  const proCheckout = await callWorker(env, "POST", "/billing/checkout", { headers: bearer(sessionToken) });
  assert.equal(proCheckout.status, 409);
  const portal = await callWorker(env, "POST", "/billing/portal", { headers: bearer(sessionToken) });
  assert.deepEqual(await portal.json(), { url: "https://billing.stripe.com/p/session/test_1" });

  // The event says "updated", but what counts is the subscription's state when it is fetched.
  fakeSubscription("sub_test_1", "cus_test_1", "canceled");
  await sendWebhook(env, { id: "evt_2", type: "customer.subscription.updated", data: { object: { id: "sub_test_1", status: "active" } } });
  assert.equal(userPlan(env).plan, "free");
});

test("a late event about an old subscription doesn't undo a newer one", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  await callWorker(env, "POST", "/billing/checkout", { headers: bearer(sessionToken) });

  fakeSubscription("sub_new", "cus_test_1", "active");
  await sendWebhook(env, { id: "evt_1", type: "customer.subscription.created", data: { object: { id: "sub_new" } } });
  fakeSubscription("sub_old", "cus_test_1", "canceled");
  await sendWebhook(env, { id: "evt_2", type: "customer.subscription.deleted", data: { object: { id: "sub_old" } } });
  assert.deepEqual(userPlan(env), { plan: "pro", stripe_customer_id: "cus_test_1", stripe_subscription_id: "sub_new" });
});

test("a subscription to some other price doesn't give Pro", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  await callWorker(env, "POST", "/billing/checkout", { headers: bearer(sessionToken) });
  fakeSubscription("sub_other", "cus_test_1", "active", "price_something_else");
  await sendWebhook(env, { id: "evt_1", type: "customer.subscription.created", data: { object: { id: "sub_other" } } });
  assert.equal(userPlan(env).plan, "free");
});

test("a renewal invoice (newer API shape) keeps the subscription in step", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  await callWorker(env, "POST", "/billing/checkout", { headers: bearer(sessionToken) });
  fakeSubscription("sub_test_1", "cus_test_1", "active");
  await sendWebhook(env, {
    id: "evt_1",
    type: "invoice.paid",
    data: { object: { id: "in_1", parent: { subscription_details: { subscription: "sub_test_1" } } } },
  });
  assert.equal(userPlan(env).plan, "pro");
  const grants = env.DB.sqlite.prepare("SELECT credit_type, amount_delta FROM credit_ledger WHERE event_type = 'grant' AND period_key LIKE 'pro:%' ORDER BY credit_type").all().map((row: any) => ({ ...row }));
  assert.deepEqual(grants, [
    { credit_type: "question", amount_delta: 150 },
    { credit_type: "task", amount_delta: 5 },
  ]);
  await sendWebhook(env, {
    id: "evt_1_replay",
    type: "invoice.paid",
    data: { object: { id: "in_1", parent: { subscription_details: { subscription: "sub_test_1" } } } },
  });
  assert.equal(env.DB.sqlite.prepare("SELECT COUNT(*) AS count FROM credit_ledger WHERE event_type = 'grant' AND period_key LIKE 'pro:%'").get()?.count, 2);
});

test("webhook receipts skip an already processed event and record a retry after failure", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  mock.method(console, "error", () => {});
  await callWorker(env, "POST", "/billing/checkout", { headers: bearer(sessionToken) });
  const event = { id: "evt_receipt", type: "customer.subscription.updated", data: { object: { id: "sub_receipt" } } };
  const failed = await sendWebhook(env, event);
  assert.equal(failed.status, 500);
  let receipt = { ...env.DB.sqlite.prepare("SELECT processing_status, attempt_count, last_error FROM stripe_webhook_events WHERE event_id = ?1").get("evt_receipt") as any };
  assert.deepEqual(receipt, { processing_status: "failed", attempt_count: 1, last_error: "stripe-404" });

  fakeSubscription("sub_receipt", "cus_test_1", "active");
  const processed = await sendWebhook(env, event);
  assert.equal(processed.status, 200);
  receipt = { ...env.DB.sqlite.prepare("SELECT processing_status, attempt_count, last_error FROM stripe_webhook_events WHERE event_id = ?1").get("evt_receipt") as any };
  assert.deepEqual(receipt, { processing_status: "processed", attempt_count: 2, last_error: null });
  const requestCount = stripeRequests("/v1/subscriptions/").length;
  const duplicate = await sendWebhook(env, event);
  assert.deepEqual(await duplicate.json(), { received: true, duplicate: true });
  assert.equal(stripeRequests("/v1/subscriptions/").length, requestCount);
});

test("daily Stripe reconciliation refreshes stale linked subscriptions", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  await callWorker(env, "POST", "/billing/checkout", { headers: bearer(sessionToken) });
  fakeSubscription("sub_reconcile", "cus_test_1", "active");
  env.DB.sqlite.prepare("UPDATE users SET stripe_subscription_id = ?1, stripe_last_synced_at = NULL WHERE stripe_customer_id = ?2").run("sub_reconcile", "cus_test_1");
  const result = await reconcileStripeSubscriptions(env, 1_900_000_000);
  assert.deepEqual(result, { checked: 1, failed: 0 });
  assert.equal(userPlan(env).plan, "pro");
  assert.equal(env.DB.sqlite.prepare("SELECT stripe_last_synced_at FROM users").get()?.stripe_last_synced_at, 1_900_000_000);
});

test("an unsigned or wrongly signed webhook changes nothing", async () => {
  const { env, sessionToken } = await setUpSignedInUser({ SPOOKY_APP_SECRET: "app-secret" });
  await callWorker(env, "POST", "/billing/checkout", { headers: { ...bearer(sessionToken), "x-spooky-app-secret": "app-secret" } });
  fakeSubscription("sub_test_1", "cus_test_1", "active");
  const forgedEvent = { id: "evt_1", type: "customer.subscription.created", data: { object: { id: "sub_test_1" } } };

  const unsigned = await callWorker(env, "POST", "/stripe/webhook", { body: forgedEvent });
  assert.equal(unsigned.status, 400);
  const wronglySigned = await sendWebhook(env, forgedEvent, "whsec_attacker");
  assert.equal(wronglySigned.status, 400);
  assert.equal(userPlan(env).plan, "free");

  // Stripe can't send the app secret, and doesn't need to.
  const genuine = await sendWebhook(env, forgedEvent);
  assert.equal(genuine.status, 200);
  assert.equal(userPlan(env).plan, "pro");
});

test("without Stripe keys, upgrading says it isn't set up", async () => {
  const { env, sessionToken } = await setUpSignedInUser({ STRIPE_SECRET_KEY: undefined });
  const checkoutResponse = await callWorker(env, "POST", "/billing/checkout", { headers: bearer(sessionToken) });
  assert.equal(checkoutResponse.status, 503);
  const account = (await (await callWorker(env, "GET", "/account", { headers: bearer(sessionToken) })).json()) as any;
  assert.equal(account.can_upgrade, false);
});

test("Checkout stays disabled until tax and approved countries are configured", async () => {
  const { env, sessionToken } = await setUpSignedInUser({ STRIPE_TAX_ENABLED: "false", STRIPE_ALLOWED_COUNTRIES: "" });
  const response = await callWorker(env, "POST", "/billing/checkout", { headers: bearer(sessionToken) });
  assert.equal(response.status, 503);
  const account = (await (await callWorker(env, "GET", "/account", { headers: bearer(sessionToken) })).json()) as any;
  assert.equal(account.can_upgrade, false);
  assert.equal(stripeRequests("/v1/checkout/sessions").length, 0);
});

test("Checkout refuses requests from countries outside the configured allowlist", async () => {
  const { env, sessionToken } = await setUpSignedInUser();
  const response = await callWorker(env, "POST", "/billing/checkout", {
    headers: bearer(sessionToken),
    country: "CA",
  });
  assert.equal(response.status, 403);
  assert.equal(stripeRequests("/v1/checkout/sessions").length, 0);
});

test("the pages Stripe sends the browser back to are plain pages", async () => {
  const env = createTestEnv({ SPOOKY_APP_SECRET: "app-secret" });
  for (const path of ["/checkout/success?session_id=cs_test_1", "/checkout/cancelled", "/billing/return"]) {
    const page = await callWorker(env, "GET", path);
    assert.equal(page.status, 200, path);
    assert.match(page.headers.get("content-type")!, /text\/html/);
  }
});
