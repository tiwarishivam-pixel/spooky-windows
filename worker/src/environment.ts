/**
 * The worker's bindings, secrets and vars, plus the small part of the D1 API
 * this worker uses (declared here so the tests can run the same SQL on
 * Node's built-in SQLite without Cloudflare's type packages).
 */

export interface D1PreparedStatement {
  bind(...values: unknown[]): D1PreparedStatement;
  first<RowType = Record<string, unknown>>(): Promise<RowType | null>;
  all<RowType = Record<string, unknown>>(): Promise<{ results: RowType[] }>;
  run(): Promise<{ meta: { changes: number } }>;
}

export interface D1Database {
  prepare(query: string): D1PreparedStatement;
}

export interface Env {
  // Upstream services (secrets, except the voice ID which is a var).
  ANTHROPIC_API_KEY: string;
  ELEVENLABS_API_KEY: string;
  ELEVENLABS_VOICE_ID: string;
  ASSEMBLYAI_API_KEY: string;
  // Optional: when set, every app request must send it as x-spooky-app-secret.
  SPOOKY_APP_SECRET?: string;

  // Accounts.
  DB: D1Database;
  // Signs session tokens and sign-in code hashes. Rotating it signs everyone out.
  SESSION_SIGNING_SECRET: string;
  // Sends the sign-in codes. Without it, codes can only be printed to the log (below).
  RESEND_API_KEY?: string;
  // The From address of the sign-in email, on a domain verified with Resend.
  SIGN_IN_EMAIL_FROM?: string;
  // Local development only: "log" prints sign-in codes to the wrangler console instead of emailing them.
  SIGN_IN_CODE_DELIVERY?: string;
  // Comma-separated owner/admin email allowlist. Empty means admin access is disabled.
  ADMIN_EMAILS?: string;
  // Notification-only thresholds. These never stop requests or change customer credits.
  PROVIDER_SPEND_ALERT_THRESHOLDS_USD?: string;
  OPERATIONAL_ERROR_ALERT_COUNT?: string;
  // Per-Pro-user combined Anthropic, ElevenLabs and AssemblyAI budget per Stripe billing cycle.
  PRO_USER_PROVIDER_BUDGET_USD?: string;

  // Payments (Stripe). Without them, sign-in and the free plan still work.
  STRIPE_SECRET_KEY?: string;
  STRIPE_WEBHOOK_SECRET?: string;
  // The $19 USD monthly price of the Spooky Pro product.
  STRIPE_PRO_PRICE_ID?: string;
  // Checkout remains disabled until Stripe Tax and an owner-reviewed country allowlist are configured.
  STRIPE_TAX_ENABLED?: string;
  STRIPE_ALLOWED_COUNTRIES?: string;
}
