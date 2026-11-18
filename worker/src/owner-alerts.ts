import type { D1Database, Env } from "./environment.ts";

const MICROS_PER_DOLLAR = 1_000_000;
const DEFAULT_SPEND_THRESHOLDS_USD = [25, 50, 100];
const DEFAULT_OPERATIONAL_ERROR_THRESHOLD = 5;

interface OwnerAlert {
  alert_key: string;
  alert_type: "provider_spend" | "operational_errors";
  period_key: string;
  threshold_value: number;
  observed_value: number;
  status: "pending" | "sent";
  attempt_count: number;
}

/** Daily, content-free, notification-only email alerts. They never gate customer requests. */
export async function sendOwnerAlerts(db: D1Database, env: Env, nowSeconds: number): Promise<void> {
  await enqueueSpendAlerts(db, env, nowSeconds);
  await enqueueOperationalErrorAlert(db, env, nowSeconds);
  await deliverPendingAlerts(db, env, nowSeconds);
}

async function enqueueSpendAlerts(db: D1Database, env: Env, nowSeconds: number): Promise<void> {
  const thresholds = parseSpendThresholds(env.PROVIDER_SPEND_ALERT_THRESHOLDS_USD);
  if (!thresholds.length) return;
  const date = new Date(nowSeconds * 1000);
  const year = date.getUTCFullYear();
  const month = String(date.getUTCMonth() + 1).padStart(2, "0");
  const periodKey = `${year}-${month}`;
  const monthStart = Math.floor(Date.UTC(year, date.getUTCMonth(), 1) / 1000);
  const usage = await db.prepare(
    "SELECT COALESCE(SUM(cost_micros), 0) AS cost_micros FROM provider_usage_events WHERE created_at >= ?1"
  ).bind(monthStart).first<{ cost_micros: number }>();
  const spendMicros = Math.max(0, Math.floor(Number(usage?.cost_micros ?? 0)));
  for (const threshold of thresholds) {
    const thresholdMicros = Math.round(threshold * MICROS_PER_DOLLAR);
    if (spendMicros < thresholdMicros) continue;
    await enqueueAlert(db, {
      alertKey: `provider-spend:${periodKey}:${thresholdMicros}`,
      alertType: "provider_spend",
      periodKey,
      thresholdValue: thresholdMicros,
      observedValue: spendMicros,
      nowSeconds,
    });
  }
}

async function enqueueOperationalErrorAlert(db: D1Database, env: Env, nowSeconds: number): Promise<void> {
  const threshold = positiveInteger(env.OPERATIONAL_ERROR_ALERT_COUNT, DEFAULT_OPERATIONAL_ERROR_THRESHOLD);
  const count = await db.prepare("SELECT COUNT(*) AS count FROM operational_events WHERE created_at >= ?1")
    .bind(nowSeconds - 86_400).first<{ count: number }>();
  const observed = Math.max(0, Math.floor(Number(count?.count ?? 0)));
  if (observed < threshold) return;
  const day = new Date(nowSeconds * 1000).toISOString().slice(0, 10);
  await enqueueAlert(db, {
    alertKey: `operational-errors:${day}:${threshold}`,
    alertType: "operational_errors",
    periodKey: day,
    thresholdValue: threshold,
    observedValue: observed,
    nowSeconds,
  });
}

async function enqueueAlert(
  db: D1Database,
  alert: { alertKey: string; alertType: OwnerAlert["alert_type"]; periodKey: string; thresholdValue: number; observedValue: number; nowSeconds: number }
): Promise<void> {
  await db.prepare(
    `INSERT OR IGNORE INTO owner_alerts
      (alert_key, alert_type, period_key, threshold_value, observed_value, status, attempt_count, created_at, updated_at)
     VALUES (?1, ?2, ?3, ?4, ?5, 'pending', 0, ?6, ?6)`
  ).bind(alert.alertKey, alert.alertType, alert.periodKey, alert.thresholdValue, alert.observedValue, alert.nowSeconds).run();
}

async function deliverPendingAlerts(db: D1Database, env: Env, nowSeconds: number): Promise<void> {
  const owners = (env.ADMIN_EMAILS ?? "").split(",").map((email) => email.trim()).filter(Boolean);
  if (!owners.length || !env.RESEND_API_KEY || !env.SIGN_IN_EMAIL_FROM) return;
  const pending = await db.prepare(
    "SELECT alert_key, alert_type, period_key, threshold_value, observed_value, status, attempt_count FROM owner_alerts WHERE status = 'pending' ORDER BY created_at LIMIT 20"
  ).all<OwnerAlert>();
  for (const alert of pending.results) {
    await db.prepare("UPDATE owner_alerts SET attempt_count = attempt_count + 1, updated_at = ?2 WHERE alert_key = ?1 AND status = 'pending'")
      .bind(alert.alert_key, nowSeconds).run();
    try {
      const message = formatAlert(alert);
      for (const owner of owners) await sendEmail(env, owner, message.subject, message.text);
      await db.prepare("UPDATE owner_alerts SET status = 'sent', sent_at = ?2, updated_at = ?2 WHERE alert_key = ?1 AND status = 'pending'")
        .bind(alert.alert_key, nowSeconds).run();
    } catch {
      // Leave pending for the next daily run; never include upstream response content in logs.
      console.error("Owner alert delivery failed");
    }
  }
}

function formatAlert(alert: OwnerAlert): { subject: string; text: string } {
  if (alert.alert_type === "provider_spend") {
    const threshold = alert.threshold_value / MICROS_PER_DOLLAR;
    const observed = alert.observed_value / MICROS_PER_DOLLAR;
    return {
      subject: `Spooky provider spend estimate reached $${threshold.toFixed(2)}`,
      text: [
        `Recorded provider usage for ${alert.period_key} is about $${observed.toFixed(2)} USD, crossing your $${threshold.toFixed(2)} notification threshold.`,
        "This is an app-side estimate from reported usage; provider invoices may differ, and unreported AssemblyAI sessions are not included.",
        "This is a notification only. Spooky continues serving requests and does not impose a monthly dollar cap.",
        "Review provider invoices and the /admin dashboard.",
      ].join("\n\n"),
    };
  }
  return {
    subject: "Spooky has repeated provider or Worker errors",
    text: `The Worker recorded ${alert.observed_value} provider or Worker errors in the 24-hour window checked on ${alert.period_key} UTC (notification threshold: ${alert.threshold_value}). Review the content-free error feed in /admin.`,
  };
}

async function sendEmail(env: Env, email: string, subject: string, text: string): Promise<void> {
  const response = await fetch("https://api.resend.com/emails", {
    method: "POST",
    headers: { authorization: `Bearer ${env.RESEND_API_KEY}`, "content-type": "application/json" },
    body: JSON.stringify({ from: env.SIGN_IN_EMAIL_FROM, to: [email], subject, text }),
  });
  if (!response.ok) throw new Error(`Resend rejected owner alert (${response.status})`);
}

function parseSpendThresholds(value?: string): number[] {
  if (value === undefined) return DEFAULT_SPEND_THRESHOLDS_USD;
  return [...new Set(value.split(",").map((entry) => Number(entry.trim())))]
    .filter((threshold) => Number.isFinite(threshold) && threshold > 0 && threshold <= 1_000_000)
    .sort((left, right) => left - right);
}

function positiveInteger(value: string | undefined, fallback: number): number {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : fallback;
}
