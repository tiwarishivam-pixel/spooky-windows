/**
 * Spooky Pro through Stripe: Checkout to subscribe, the Customer Portal to
 * cancel or change the card, and a webhook that keeps each user's plan in
 * step with their subscription.
 *
 * Calls the Stripe REST API with fetch (form-encoded), so the worker needs
 * no SDK. Every user gets a Stripe Customer before their first Checkout, and
 * its ID is stored on the user, so every subscription event can be traced
 * back to a user through the customer it belongs to.
 *
 * The webhook never trusts the state inside an event: events can arrive late
 * or out of order, so it fetches the subscription and applies its current status.
 */

import type { UserRow } from "./accounts.ts";
import type { Env } from "./environment.ts";
import { bytesToHex, constantTimeEqual, hmacSha256 } from "./session-tokens.ts";
import { grantCredits } from "./credit-ledger.ts";

const PRO_QUESTION_CREDITS = 150;
const PRO_TASK_CREDITS = 5;

export const STRIPE_API_VERSION = "2026-09-30.endive";
// past_due keeps Pro while Stripe retries the card; it ends as canceled or unpaid if every retry fails.
const PRO_SUBSCRIPTION_STATUSES = new Set(["active", "trialing", "past_due"]);
const WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS = 300;
// Tags Spooky's Checkout Sessions in the Stripe Dashboard.
const CHECKOUT_INTEGRATION_IDENTIFIER = "spooky_pro_upgrade_qzmvhtrk";

export class StripeRequestError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export function isBillingConfigured(env: Env): boolean {
  return Boolean(env.STRIPE_SECRET_KEY && env.STRIPE_PRO_PRICE_ID);
}

export function allowedCheckoutCountries(env: Env): Set<string> {
  return new Set((env.STRIPE_ALLOWED_COUNTRIES ?? "").split(",").map((country) => country.trim().toUpperCase()).filter(Boolean));
}

export function isCheckoutConfigured(env: Env): boolean {
  const countries = allowedCheckoutCountries(env);
  return isBillingConfigured(env) && env.STRIPE_TAX_ENABLED === "true" && countries.size > 0 &&
    [...countries].every((country) => /^[A-Z]{2}$/.test(country));
}

async function callStripe(
  env: Env,
  method: "GET" | "POST" | "DELETE",
  path: string,
  formFields?: Record<string, string>,
  idempotencyKey?: string
): Promise<any> {
  const requestHeaders: Record<string, string> = {
    authorization: `Bearer ${env.STRIPE_SECRET_KEY}`,
    "stripe-version": STRIPE_API_VERSION,
  };
  if (formFields) {
    requestHeaders["content-type"] = "application/x-www-form-urlencoded";
  }
  if (idempotencyKey) {
    requestHeaders["idempotency-key"] = idempotencyKey;
  }
  const response = await fetch(`https://api.stripe.com${path}`, {
    method,
    headers: requestHeaders,
    body: formFields ? new URLSearchParams(formFields).toString() : undefined,
  });
  const responseBody: any = await response.json();
  if (!response.ok) {
    throw new StripeRequestError(
      `Stripe ${method} ${path} failed (${response.status}): ${responseBody?.error?.message ?? "no message"}`,
      response.status
    );
  }
  return responseBody;
}

// MARK: - Checkout and the Customer Portal

async function ensureStripeCustomer(env: Env, user: UserRow): Promise<string> {
  if (user.stripe_customer_id) {
    return user.stripe_customer_id;
  }
  // The idempotency key makes two Upgrade clicks at once create one customer, not two.
  const customer = await callStripe(
    env,
    "POST",
    "/v1/customers",
    { email: user.email, "metadata[spooky_user_id]": user.id },
    `spooky-customer-${user.id}`
  );
  await env.DB.prepare("UPDATE users SET stripe_customer_id = ?1 WHERE id = ?2 AND stripe_customer_id IS NULL")
    .bind(customer.id, user.id)
    .run();
  const storedCustomer = await env.DB.prepare("SELECT stripe_customer_id FROM users WHERE id = ?1")
    .bind(user.id)
    .first<{ stripe_customer_id: string | null }>();
  return storedCustomer?.stripe_customer_id ?? customer.id;
}

/** A Stripe-hosted Checkout page for the $19 a month Pro subscription. */
export async function createProCheckoutUrl(env: Env, user: UserRow, workerOrigin: string): Promise<string> {
  const customerId = await ensureStripeCustomer(env, user);
  // No payment_method_types: Stripe offers whichever methods are turned on in the Dashboard.
  const checkoutSession = await callStripe(env, "POST", "/v1/checkout/sessions", {
    mode: "subscription",
    customer: customerId,
    "line_items[0][price]": env.STRIPE_PRO_PRICE_ID!,
    "line_items[0][quantity]": "1",
    client_reference_id: user.id,
    "subscription_data[metadata][spooky_user_id]": user.id,
    "automatic_tax[enabled]": "true",
    billing_address_collection: "auto",
    "customer_update[address]": "auto",
    success_url: `${workerOrigin}/checkout/success?session_id={CHECKOUT_SESSION_ID}`,
    cancel_url: `${workerOrigin}/checkout/cancelled`,
    integration_identifier: CHECKOUT_INTEGRATION_IDENTIFIER,
  });
  return checkoutSession.url;
}

/** The Stripe Customer Portal, where a Pro user cancels or updates their card. */
export async function createBillingPortalUrl(env: Env, user: UserRow, workerOrigin: string): Promise<string> {
  const customerId = await ensureStripeCustomer(env, user);
  const portalSession = await callStripe(env, "POST", "/v1/billing_portal/sessions", {
    customer: customerId,
    return_url: `${workerOrigin}/billing/return`,
  });
  return portalSession.url;
}

/** Cancels a subscription immediately as part of a confirmed account deletion. */
export async function cancelStripeSubscription(env: Env, subscriptionId: string): Promise<void> {
  if (!env.STRIPE_SECRET_KEY) throw new StripeRequestError("Stripe cancellation is not configured.", 503);
  await callStripe(env, "DELETE", `/v1/subscriptions/${encodeURIComponent(subscriptionId)}`);
}

// MARK: - Webhook

/**
 * Checks the Stripe-Signature header: t=<timestamp>,v1=<hex HMAC-SHA256 of "t.payload">.
 * The timestamp check stops an old, captured event from being replayed.
 */
export async function verifyStripeSignature(
  payloadText: string,
  signatureHeader: string | null,
  webhookSecret: string,
  nowSeconds: number
): Promise<boolean> {
  if (!signatureHeader) {
    return false;
  }
  let timestamp: number | null = null;
  const signatures: string[] = [];
  for (const headerPart of signatureHeader.split(",")) {
    const [partName, partValue] = headerPart.split("=", 2);
    if (partName === "t") {
      timestamp = Number(partValue);
    } else if (partName === "v1" && partValue) {
      signatures.push(partValue);
    }
  }
  if (timestamp === null || !Number.isFinite(timestamp) || signatures.length === 0) {
    return false;
  }
  if (Math.abs(nowSeconds - timestamp) > WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS) {
    return false;
  }
  const expectedSignature = bytesToHex(await hmacSha256(webhookSecret, `${timestamp}.${payloadText}`));
  return signatures.some((signature) => constantTimeEqual(signature, expectedSignature));
}

export async function handleStripeEvent(
  env: Env,
  stripeEvent: { type: string; data: { object: any } },
  nowSeconds = Math.floor(Date.now() / 1000)
): Promise<void> {
  const eventObject = stripeEvent.data.object;
  switch (stripeEvent.type) {
    case "checkout.session.completed":
    case "checkout.session.async_payment_succeeded": {
      if (eventObject.mode !== "subscription" || !eventObject.subscription) {
        return;
      }
      // Normally the customer was linked before Checkout; this covers a link that didn't get saved.
      const customerId = stripeObjectId(eventObject.customer);
      if (eventObject.client_reference_id && customerId) {
        await env.DB.prepare("UPDATE users SET stripe_customer_id = ?1 WHERE id = ?2 AND stripe_customer_id IS NULL")
          .bind(customerId, eventObject.client_reference_id)
          .run();
      }
      await syncSubscription(env, stripeObjectId(eventObject.subscription)!, undefined, nowSeconds);
      return;
    }
    case "customer.subscription.created":
    case "customer.subscription.updated":
    case "customer.subscription.deleted":
    case "customer.subscription.paused":
    case "customer.subscription.resumed":
      await syncSubscription(env, eventObject.id, undefined, nowSeconds);
      return;
    case "invoice.paid": {
      const subscriptionId = stripeObjectId(
        eventObject.subscription ?? eventObject.parent?.subscription_details?.subscription
      );
      if (subscriptionId) {
        await syncSubscription(env, subscriptionId, {
          invoiceId: eventObject.id,
          periodStart: eventObject.period_start,
          periodEnd: eventObject.period_end,
        }, nowSeconds);
      }
      return;
    }
    case "invoice.payment_failed": {
      // Older API versions put the subscription on the invoice; newer ones under parent.subscription_details.
      const subscriptionId = stripeObjectId(
        eventObject.subscription ?? eventObject.parent?.subscription_details?.subscription
      );
      if (subscriptionId) {
        await syncSubscription(env, subscriptionId, undefined, nowSeconds);
      }
      return;
    }
    default:
      return;
  }
}

/** Daily bounded catch-up for subscriptions whose webhook delivery was missed. */
export async function reconcileStripeSubscriptions(env: Env, nowSeconds: number, batchSize = 50): Promise<{ checked: number; failed: number }> {
  const staleBefore = nowSeconds - 86_400;
  const rows = await env.DB.prepare(
    `SELECT stripe_subscription_id FROM users
     WHERE stripe_subscription_id IS NOT NULL
       AND (stripe_last_synced_at IS NULL OR stripe_last_synced_at <= ?1)
     ORDER BY COALESCE(stripe_last_synced_at, 0) ASC LIMIT ?2`
  ).bind(staleBefore, Math.max(1, Math.min(batchSize, 100))).all<{ stripe_subscription_id: string }>();
  let failed = 0;
  for (const row of rows.results) {
    try {
      await syncSubscription(env, row.stripe_subscription_id, undefined, nowSeconds);
    } catch (error) {
      failed += 1;
      // Keep diagnostics content-free. A stale row will be retried on the next daily run.
      console.error("[stripe-reconciliation] subscription sync failed", error instanceof StripeRequestError ? error.status : "worker-error");
    }
  }
  return { checked: rows.results.length, failed };
}

/** Fetches the subscription and sets its customer's plan from its current status. */
export async function syncSubscription(
  env: Env,
  subscriptionId: string,
  paidInvoice?: { invoiceId: string; periodStart?: number; periodEnd?: number },
  nowSeconds = Math.floor(Date.now() / 1000)
): Promise<void> {
  const subscription = await callStripe(env, "GET", `/v1/subscriptions/${encodeURIComponent(subscriptionId)}`);
  const customerId = stripeObjectId(subscription.customer);
  const isForProPrice = (subscription.items?.data ?? []).some(
    (subscriptionItem: any) => subscriptionItem?.price?.id === env.STRIPE_PRO_PRICE_ID
  );
  const plan = PRO_SUBSCRIPTION_STATUSES.has(subscription.status) && isForProPrice ? "pro" : "free";

  // A subscription that gives Pro always applies. One that doesn't only applies if it is
  // the subscription we track, so a late event about an old, cancelled one can't undo a new one.
  const item = (subscription.items?.data ?? []).find(
    (subscriptionItem: any) => subscriptionItem?.price?.id === env.STRIPE_PRO_PRICE_ID
  );
  const periodStart = Number(item?.current_period_start ?? subscription.current_period_start ?? paidInvoice?.periodStart);
  const periodEnd = Number(item?.current_period_end ?? subscription.current_period_end ?? paidInvoice?.periodEnd);
  const update = await env.DB.prepare(
    `UPDATE users SET plan = ?1, stripe_subscription_id = ?2, stripe_subscription_status = ?3,
       billing_period_start = CASE WHEN ?4 > 0 THEN ?4 ELSE billing_period_start END,
       billing_period_end = CASE WHEN ?5 > 0 THEN ?5 ELSE billing_period_end END,
       cancel_at_period_end = ?6,
       stripe_price_id = ?7, stripe_last_synced_at = ?9
     WHERE stripe_customer_id = ?8 AND (?1 = 'pro' OR stripe_subscription_id IS NULL OR stripe_subscription_id = ?2)`
  )
    .bind(
      plan,
      subscription.id,
      subscription.status,
      periodStart,
      periodEnd,
      subscription.cancel_at_period_end ? 1 : 0,
      isForProPrice ? env.STRIPE_PRO_PRICE_ID : null,
      customerId,
      nowSeconds
    )
    .run();

  if (paidInvoice?.invoiceId && plan === "pro" && periodStart > 0 && periodEnd > periodStart) {
    const user = await env.DB.prepare("SELECT id FROM users WHERE stripe_customer_id = ?1")
      .bind(customerId)
      .first<{ id: string }>();
    if (user) {
      const periodKey = `pro:${periodStart}`;
      const common = {
        userId: user.id,
        periodKey,
        nowSeconds,
        expiresAt: periodEnd,
      };
      await grantCredits(env.DB, {
        ...common,
        creditType: "question",
        credits: PRO_QUESTION_CREDITS,
        idempotencyKey: `invoice:${paidInvoice.invoiceId}:question`,
        reason: "paid-subscription-invoice",
      });
      await grantCredits(env.DB, {
        ...common,
        creditType: "task",
        credits: PRO_TASK_CREDITS,
        idempotencyKey: `invoice:${paidInvoice.invoiceId}:task`,
        reason: "paid-subscription-invoice",
      });
    }
  }
  console.log(
    `[stripe] subscription ${subscription.id} is ${subscription.status}: customer ${customerId} -> ${plan}` +
      (update.meta.changes === 0 ? " (no matching user changed)" : "")
  );
}

function stripeObjectId(objectOrId: unknown): string | null {
  if (typeof objectOrId === "string") {
    return objectOrId;
  }
  if (objectOrId && typeof objectOrId === "object" && typeof (objectOrId as { id?: unknown }).id === "string") {
    return (objectOrId as { id: string }).id;
  }
  return null;
}
