# Owner checklist for launching Spooky

This guide tells the product owner what to configure outside the codebase. Work through it in order. Use **test mode/staging first**. Production checkout stays disabled until tax/legal review and the release checks are complete.

## Gather these non-secret details

- The email address you want on the `/admin` owner allowlist.
- The domain you control for sign-in and support email, plus the exact addresses you want (for example, `sign-in@yourdomain.com` and `support@yourdomain.com`).
- The URL of the customer feedback form. Set it alongside the support email in the release build settings so both links appear in the app panel.
- Your business/home country and the countries a qualified tax adviser approves for launch.
- Access to a Windows PC or Windows Sandbox that can be used for a clean install and uninstall test.
- An Azure subscription for the planned installer signing setup.

Do not send API keys, Stripe keys, webhook secrets, signing credentials, or personal identity documents in chat. Keep secrets in a password manager until entering them into Cloudflare. Do not commit them to GitHub.

## 1. Set up the three AI providers

For each provider, sign in to its developer account, add a payment method or billing arrangement, and set the usage notifications available in that account. There is **no fixed $100 stop** in the product. These provider alerts notify you; they do not pause customer requests.

- **Anthropic:** create an API Console account, set up API billing, and create a Claude API key. This is separate from a Claude chat subscription. Store it as `ANTHROPIC_API_KEY`.
- **AssemblyAI:** create a project/API key, set up billing, and configure usage/balance alerts. Store it as `ASSEMBLYAI_API_KEY`.
- **ElevenLabs:** create an API key for the workspace, set billing and any key-level quota/notifications you want, and store it as `ELEVENLABS_API_KEY`.

The Worker can email the owner when recorded monthly provider-cost estimates cross `$25`, `$50`, and `$100`, and when it records at least 5 provider/Worker errors in a 24-hour window. These thresholds are configurable Worker vars and are notifications only: they do not pause service or limit spend. Alerts run in the daily Worker job and require `ADMIN_EMAILS`, Resend, and the verified sender to be configured. Also set provider-side usage notifications in each provider console; those can be more timely than the daily app-side estimate.

Official setup: [Anthropic API key](https://platform.claude.com/docs/en/get-api-key), [AssemblyAI account and usage](https://www.assemblyai.com/docs/account-management), and [ElevenLabs API keys](https://elevenlabs.io/docs/overview/administration/workspaces/api-keys).

## 2. Verify your email sender with Resend

1. Create a Resend account.
2. Add a sending domain or subdomain you control.
3. Copy the DNS records Resend gives you into your domain registrar/DNS provider, then wait for Resend to show the domain as verified.
4. Create an API key with sending-only access if that option is offered for your account.
5. Choose a sender string such as `Spooky <sign-in@yourdomain.com>` and keep the support address you chose above.

The app needs Resend for passwordless sign-in codes. Resend requires a domain you own to send from it; see [Resend verified domains](https://resend.com/docs/dashboard/domains/introduction).

## 3. Create Stripe test-mode products first

In Stripe Dashboard, switch to **test mode** before creating these items:

1. Create a product named **Spooky Pro**.
2. Create one recurring price: **$19 USD monthly**. Do not add annual billing or a trial.
3. Copy the test `price_...` ID; it goes in the staging Worker as `STRIPE_PRO_PRICE_ID`.
4. Enable/configure the Customer Portal so a test customer can update payment details and cancel.
5. Create a test-mode restricted secret key for the Worker. Store it for `STRIPE_SECRET_KEY`.
6. After the staging Worker is deployed, add a Stripe test webhook at `https://<staging-worker>/stripe/webhook` for these events:
   - `checkout.session.completed`
   - `checkout.session.async_payment_succeeded`
   - `customer.subscription.created`
   - `customer.subscription.updated`
   - `customer.subscription.deleted`
   - `customer.subscription.paused`
   - `customer.subscription.resumed`
   - `invoice.paid`
   - `invoice.payment_failed`
7. Copy the webhook signing secret into staging as `STRIPE_WEBHOOK_SECRET`.

**Progress (2026-11-19):** The `$19/month` test price is configured in staging, the restricted Stripe test key and a separate staging session-signing secret are saved in Cloudflare, and the Test-mode Customer Portal is configured for payment-method updates, invoice history, and cancellation at the billing-period end. Staging code deployment, test webhook/signing secret, test-only tax/country configuration, and full payment/credit lifecycle checks are still pending.

Stripe's webhook guide explains endpoint setup and signing secrets: [Stripe webhooks](https://docs.stripe.com/webhooks). Keep all of these test-mode values separate from live-mode credentials.

## 4. Create an isolated Cloudflare staging Worker and D1 database

Use a separate staging database. Never point staging at the production D1 database.

In PowerShell, from the repository's `worker` directory:

```powershell
npm install
npx wrangler login
npx wrangler d1 create spooky-accounts-staging --config wrangler.staging.toml
```

Copy the database ID Wrangler prints into `database_id` in `worker/wrangler.staging.toml`, then apply the migrations and deploy staging:

```powershell
npx wrangler d1 migrations apply spooky-accounts-staging --remote --config wrangler.staging.toml
npx wrangler deploy --config wrangler.staging.toml
```

The repository includes `worker/wrangler.staging.toml` for this isolated service. The normal `worker/wrangler.toml` is for production. Keep separate D1 IDs, Stripe test/live keys, and webhook secrets.

Before deploying staging, set its non-secret variables in `wrangler.staging.toml`:

- `STRIPE_PRO_PRICE_ID`: test-mode $19 price ID.
- `STRIPE_TAX_ENABLED`: `true` only for staging checkout tests.
- `STRIPE_ALLOWED_COUNTRIES`: a temporary test allowlist for staging only.
- `ADMIN_EMAILS`: your owner email.
- `SIGN_IN_EMAIL_FROM`: your verified Resend sender.

Add secrets interactively from the `worker` directory. Each command prompts for the value; use the matching **test/staging** secret where applicable:

```powershell
npx wrangler secret put ANTHROPIC_API_KEY --config wrangler.staging.toml
npx wrangler secret put ASSEMBLYAI_API_KEY --config wrangler.staging.toml
npx wrangler secret put ELEVENLABS_API_KEY --config wrangler.staging.toml
npx wrangler secret put SESSION_SIGNING_SECRET --config wrangler.staging.toml
npx wrangler secret put RESEND_API_KEY --config wrangler.staging.toml
npx wrangler secret put STRIPE_SECRET_KEY --config wrangler.staging.toml
npx wrangler secret put SPOOKY_APP_SECRET --config wrangler.staging.toml
```

Generate `SESSION_SIGNING_SECRET` locally with `python -c "import secrets; print(secrets.token_urlsafe(48))"`, then paste it only into Wrangler's interactive prompt. After the staging webhook exists, add its `whsec_...` value with `npx wrangler secret put STRIPE_WEBHOOK_SECRET --config wrangler.staging.toml`. Cloudflare documents that `wrangler secret put` publishes a new Worker version, so run it against staging while you are testing: [Cloudflare Worker secrets](https://developers.cloudflare.com/workers/configuration/secrets/).

Test sign-in, `/admin`, billing, credit grants/refunds, cancellation, account deletion, provider usage, and task history in staging. Stripe Tax setup varies by business location; get the country and registration decisions from your tax adviser before enabling **live** tax or Checkout. [Stripe Tax](https://docs.stripe.com/tax).

## 5. Approve launch countries and legal pages

Ask a qualified tax adviser to confirm the countries where the business may sell and its registration/collection duties. Stripe Tax calculates tax where configured; it does not replace your decision about where the business is registered or which markets are approved.

Before enabling paid checkout in production, finish and publish reviewed:

- Privacy policy, terms, subscription renewal/cancellation, and refund policy.
- The approved country list and Stripe Tax registration/product-tax setup for those countries.
- The support email and feedback form.

Then set production `STRIPE_TAX_ENABLED=true` and `STRIPE_ALLOWED_COUNTRIES` to only the approved ISO two-letter country codes. Leave the production values false/empty until this is done; Checkout is designed to stay disabled in that state.

## 6. Prepare production Cloudflare and Stripe

After staging passes:

1. Create a **different production D1** named `spooky-accounts` and put its ID in `worker/wrangler.toml`.
2. Apply migrations with `npx wrangler d1 migrations apply spooky-accounts --remote` from `worker`.
3. In Stripe **live mode**, create/confirm Spooky Pro at $19/month, enable its Customer Portal, create a restricted live key, and create the production webhook with the same event list as staging. Do not reuse test-mode keys or `whsec_` values.
4. Set `ADMIN_EMAILS` to your owner email and `SIGN_IN_EMAIL_FROM` to the verified Resend sender.
5. Add production secrets using `npx wrangler secret put <SECRET_NAME>` from `worker`: `ANTHROPIC_API_KEY`, `ASSEMBLYAI_API_KEY`, `ELEVENLABS_API_KEY`, `SESSION_SIGNING_SECRET`, `RESEND_API_KEY`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, and `SPOOKY_APP_SECRET`.
6. Keep live Checkout disabled until the approved tax countries and legal pages are ready. Then set the Stripe price ID, tax flag, and approved countries in `worker/wrangler.toml` and deploy with `npx wrangler deploy`.
7. Set up D1 backups and perform a restore drill. D1 Time Travel retention varies by Cloudflare plan; verify it covers the selected 30-day retention requirement or add scheduled exports. See [D1 Time Travel and backups](https://developers.cloudflare.com/d1/reference/time-travel/).

## 7. Sign and test the Windows release

1. In the Azure Portal, create an Artifact Signing account in a supported region.
2. Complete the appropriate **individual** or **organization** identity validation in the portal; Microsoft says this validation step is portal-only.
3. Create a **Public Trust** certificate profile after the identity is validated.
4. Install Microsoft's signing client and Windows SDK signing tools on the build PC and sign in with `az login`.
5. Copy [artifact-signing-metadata.example.json](../artifact-signing-metadata.example.json) to the ignored local file `artifact-signing-metadata.json`; replace the endpoint, account, and profile placeholders using the values from Azure. This metadata contains identifiers, not signing keys.
6. Create the local, git-ignored `release.env` from `release.env.example`; set `SPOOKY_WORKER_URL`, the matching `SPOOKY_WORKER_APP_SECRET`, `SPOOKY_SUPPORT_EMAIL`, and `SPOOKY_FEEDBACK_URL`. The support and feedback links appear in the app panel; no diagnostics are attached automatically.
7. Run `powershell -ExecutionPolicy Bypass -File scripts\build_installer.ps1 -FreshVenv -Sign`. The script signs and verifies `Spooky.exe`, then asks Inno Setup to sign and verify the installer and generated uninstaller. Install on a clean Windows environment, test sign-in/voice/billing/usage, test update and uninstall, and run computer-use tests while supervised.

Microsoft's current sequence is in [Artifact Signing quickstart](https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart).
Check that Public Trust is available for your country and business type before creating resources: Microsoft's current quickstart limits individual developers to the United States and Canada and lists eligible countries for organizations. If you are not eligible, choose a signing provider that supports your legal location before publishing a Windows installer.

## What to give Codex to continue

You can tell me when each step is complete and provide only non-secret values needed in project configuration: owner email, support/sender addresses, the staging/production Worker URLs, D1 IDs, Stripe price IDs, and approved country codes. Enter keys and webhook secrets only in Cloudflare's secure prompts/dashboard. Do not send identity documents here; complete Azure identity checks in the Azure Portal.
