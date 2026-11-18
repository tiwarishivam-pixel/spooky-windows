# Spooky v1 Launch Plan

This is the source of truth for the first public paid release. It records the decisions made on 2026-11-17/18 and the work required to ship them. Revisit the credit limits after the first month of measured production usage.

For the owner's account-by-account setup steps, use [OWNER_LAUNCH_CHECKLIST.md](OWNER_LAUNCH_CHECKLIST.md).

## Current status — 2026-11-18

**Launch status: not ready for public sales yet.** The core account, subscription-credit, customer-balance, and owner-dashboard code is implemented and pushed. Production services are not configured, and several launch controls still need implementation or live verification.

- **Product decisions:** pricing, free/pro limits, credit rules, account deletion, retention, tax approach, support shape, and rollout are recorded below.
- **Customer and owner features built:** D1 billing ledger and credit enforcement; $19 Stripe Checkout plan (external Stripe Price ID still needs setup); webhooks/reconciliation; passwordless sign-in and revocable sessions; account deletion; current usage shown in the app; configurable support email and feedback links; encrypted local recovery for computer-use and background tasks; Worker route `/admin` for user/subscription/credit/task history and provider-cost estimates. The admin route is in source but is not available publicly until the Worker is deployed and `ADMIN_EMAILS` is configured.
- **Recent correctness fixes:** task tool-use events charge/count as work; Pro Auto is billed at 3 credits even when it routes to Haiku; paid task states close in D1 and stale active task rows become paused after a day; account balances refresh after billed use; task cards show step progress; the account panel explains daily and cycle exhaustion; website copy reflects the actual wake-phrase data flow.
- **Owner emergency control:** `/admin` can pause/resume new Claude requests. A paused request is rejected before credit reservation and customers see that credits were preserved. This is a manual emergency control; it is not tied to a monthly spend threshold and does not stop TTS/transcription for work already in progress.
- **Privacy logging:** analytics no longer sends message/answer text or account email to PostHog, and routine app and Worker operational logs omit question, answer, walkthrough, window-title, wake-word, recipient, and provider-response text; error categories remain for diagnosis. The user's local memory and recent-conversation feature remain stored on that PC by design.
- **Verification:** Worker tests pass **71/71**; the full Python suite passes **381/381**; `git diff --check` is clean. Wrangler production and staging dry-run bundles both build successfully; deployment remains unverified because this checkout uses placeholder D1 IDs and no production credentials.
- **GitHub:** launch-foundation work is pushed on `codex/v1-launch-foundation`.

### Remaining launch blockers, in priority order

1. Configure provider-console usage alerts and reconcile estimates to invoices. Daily Worker email alerts for app-estimated spend thresholds and repeated service errors are implemented; they notify only and never stop requests. Usage must not automatically stop at a fixed monthly dollar amount. The manual admin pause remains available for emergencies.
2. Configure production Cloudflare D1, apply migrations, set Worker secrets/vars and owner `ADMIN_EMAILS`; configure daily backups and complete a restore drill.
3. Complete Stripe test-mode lifecycle checks, tax setup, and validate the country gate against billing-address country. The current checkout gate uses Cloudflare source-IP country, which can differ from a customer’s billing country.
4. Choose the actual support email and feedback form; publish reviewed privacy, terms, renewal/cancellation, and refund pages; complete legal/tax review and set the approved launch-country list.
5. Evaluate Azure Trusted Signing, sign the app and installer, build the release, test a clean Windows install/update/uninstall, and run supervised real-app computer-use tests.
6. Deploy the Worker and app together, configure live Stripe/Resend/provider credentials, publish the installer, and verify the public download and billing path.

No new product-policy decision is blocking the code work right now. The remaining owner inputs are account credentials/configuration, approved tax countries, support contact details, and legal/tax review.

## Product and pricing decisions

- **Launch:** public paid launch after the launch gates in this document pass.
- **Market and currency:** global audience, one **$19 USD monthly** plan. The owner changed Pro from $15 to $19 on 2026-11-18 to improve unit margin while keeping the selected allowances; this is not a guarantee of profit until actual per-user usage is measured. Checkout is enabled only in countries approved after tax and policy review; expand the country list gradually.
- **Billing provider:** Stripe Checkout and Billing, using the existing Worker integration.
- **Trial / annual / top-ups:** no Pro trial, no annual plan, no top-up packs, and no overage billing in v1. Free is the evaluation tier. When an allowance runs out, pause that use until its reset.
- **Free:** 30 question credits per UTC calendar month, at most 5 per UTC day, Haiku only, and no task credits.
- **Pro question allowance:** 150 question credits per paid billing cycle, with a daily cap of 20 question credits resetting at 00:00 UTC. The daily number is credit units, not a guaranteed number of questions.
- **Model weights for regular questions:** Haiku costs 1 question credit; Auto and Sonnet cost 3. Pro users may choose Auto, Haiku, or Sonnet. Free users may use Haiku only. Tasks always use Sonnet; the model picker applies to ordinary questions.
- **Answer length:** aim for at most about 100 spoken words for one question credit. “Continue” consumes another question credit.
- **Pro task allowance:** one task credit per task start, at most 1 per UTC day and 5 per paid billing cycle. One task credit covers up to 10 model steps across walkthroughs, computer use, and background agents. Free users have no task credits.
- **Walkthrough billing:** classify an explicit walkthrough request before it is sent; use a task credit for that task start, not a question credit. Ordinary how-to questions that do not start a walkthrough use question credits.
- **Task overrun:** at 10 steps, pause and preserve progress. Continuing later requires another task credit.
- **Task launch gate:** computer use may ship only after supervised tests on real apps. Walkthroughs and background-agent tasks are also covered by the task allowance.

## Credit and billing rules

- Grant Pro question and task allowances after Stripe confirms each invoice is paid. Process each invoice at most once.
- Pro monthly allowances reset at each paid renewal; unused credits expire at renewal. Free questions reset on the first day of each UTC month.
- For both questions and tasks, reserve the credit before starting. Charge when the first answer content / task step is produced. Refund if the upstream service fails before any answer/work begins. Once output/work starts, a user cancellation does not refund the credit.
- Daily limit reached: wait for the next UTC midnight. Monthly limit reached: wait until the next grant. No automatic charge or top-up.
- Renewal payment failure: retain Pro while Stripe retries; downgrade when Stripe marks the subscription unpaid or canceled.
- Normal cancellation: stop future renewal; retain access through the paid period end.
- Account deletion: cancel renewal and Pro access immediately, delete account data and credits, revoke sessions, and retain only billing records that must be kept.
- Refund policy: refund billing errors, review service-failure cases fairly, and follow the rules applicable to each enabled country.
- Run daily Stripe-to-D1 reconciliation to repair missed or delayed webhook state.

## Account, data, and customer visibility

- Keep Cloudflare D1 for v1. Extend the schema with an auditable credit ledger, subscription state, idempotent Stripe-event receipts, and revocable device sessions.
- Keep per-request billing metadata only (request type, credit delta, timestamp, status, idempotency reference, and provider cost). Do not store prompts, screenshots, audio, or transcripts in billing records.
- Retain usage metadata for 12 months, then delete or aggregate it. On account deletion, erase app data and balances while preserving only legally required billing records.
- Keep passwordless six-digit email-code sign-in.
- Show in the app panel: plan and subscription status, question/task balance, daily/monthly usage, reset/renewal dates, and a billing-management link.
- Provide a support email and feedback form. Attach diagnostic logs only with the user's consent.
- Publish privacy, terms, renewal/cancellation, and refund information; have legal and tax setup reviewed before accepting global payments. Correct website claims about hands-free listening and data handling.

## Cost controls and operations

- **Spend policy:** Pro is priced at $19/month. Reserve up to $10 per active Pro billing cycle for combined Anthropic, ElevenLabs, and AssemblyAI usage. This is an internal cost control; customers see only Spooky question/task credits and a generic included-usage message. No overages: when the internal allowance is exhausted, pause new provider work until renewal. The owner sees provider costs and reserved/remaining allowance in `/admin`.
- Add per-user provider-cost tracking without content logging. Validate the 1-credit Haiku / 3-credit Auto-or-Sonnet weighting and answer-length limit against real API bills; these are launch assumptions, not guaranteed margins.
- **Metering constraint:** This $10 allowance uses app-side estimated cost, not a guaranteed provider invoice limit. Anthropic organization analytics can lag hours; AssemblyAI sessions are reported by the desktop app after its direct WebSocket closes; ElevenLabs cost is estimated from billed input characters. Reconcile app-side estimates against provider invoices and retain provider-side alerts. In-flight usage or missing usage reports can cause an overshoot. See [Anthropic Usage and Cost Analytics](https://platform.claude.com/docs/en/manage-claude/usage-cost-analytics-api), [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing), [AssemblyAI account and usage docs](https://www.assemblyai.com/docs/account-management), and [ElevenLabs API pricing](https://elevenlabs.io/pricing/api).
- Require error and spend alerts for the Worker and providers, with no content in operational logs.
- D1 backups: daily, 30-day retention, and a tested restore before launch.
- Sign the installer. Evaluate Azure Trusted Signing first. Use manually downloaded signed installers for v1; defer auto-update.
- Run the Python and Worker test suites, Stripe/credit lifecycle in test mode, and a clean Windows install/uninstall test. Exercise computer use under supervision on real apps before enabling it.

## Remaining implementation work

### Progress started

- **Done:** Recorded the v1 decisions, added migration `0002_billing_ledger.sql`, and added idempotent ledger primitives for grants, reservations, commits, and refunds.
- **Done:** Stripe `invoice.paid` now creates one 150-question / 5-task grant per invoice when the subscription period is available; duplicate delivery is covered by a Worker test. The desktop Pro price label is now $19/month. Create a matching $19 Stripe Price before enabling checkout.
- **Done:** Worker requests enforce Free/Pro question balances and daily caps, Haiku/Sonnet weighting, Pro-only task credits, 10-step task caps, question first-text commit, task first-text/tool-action commit, and pre-output refunds. Free usage from the legacy monthly counter carries into its first ledger grant.
- **Done:** Explicit walkthrough phrases are classified before sending and billed to task credits; computer/background task requests carry a task ID and type. The account API and tray panel show cycle balances, daily usage, resets, renewal and payment-retry status. The model picker limits Free to Haiku and keeps tasks on Sonnet.
- **Done:** Added an owner dashboard at `/admin`, protected by a comma-separated `ADMIN_EMAILS` allowlist and passwordless email-code sign-in. It shows account/subscription counts, estimated MRR, credit usage, account details, task/credit history, Stripe webhook delivery state, and admin access history. It deliberately excludes prompts, screenshots, audio, transcripts, and raw provider errors. Admin access checks and audit recording are covered by Worker tests.
- **Done:** Stripe webhook IDs are now stored with processed/failed state and retry count, duplicate processed events are skipped, and failed deliveries can retry. A daily bounded Stripe-to-D1 subscription reconciliation refreshes up to 50 stale subscriptions per run. Errors stored for the admin view are content-free error categories.
- **Done:** Session tokens are now stored as one-way hashes in D1 and checked on every authenticated request. Sign-out revokes the current session; users can list active devices, revoke sessions, and delete their account. Account deletion cancels the Stripe subscription first, then removes D1 account/credit/session data and local memory, recent conversation, and walkthrough data. Stripe-held billing records remain where required.
- **Done:** Resuming a saved walkthrough preserves its ledger but starts a new server task ID and reserves a fresh task credit. Free accounts are told that resuming a paid task requires Pro.
- **Done:** Daily Worker cleanup now removes expired/revoked sessions and 12-month-old usage/task/admin/webhook metadata. Older credit grant records remain as billing history; old request-level credit events are deleted.
- **Done:** Daily cleanup marks task rows still active after 24 hours as paused, so a desktop crash does not leave owner history stuck on “active”.
- **Done:** Stripe Checkout is fail-closed until `STRIPE_TAX_ENABLED=true` and `STRIPE_ALLOWED_COUNTRIES` are configured. It enables Stripe automatic tax, collects needed billing-address fields, and denies Checkout requests whose Cloudflare IP country is outside the configured list.
- **Done:** Added a content-free operational error feed to `/admin` for Worker, Anthropic, ElevenLabs, and AssemblyAI failures. The dashboard shows the last 100 errors and a 24-hour count; daily cleanup removes events after 12 months. Worker logs now omit raw upstream error bodies. Provider cost metering is being added separately; no fixed-dollar auto-stop is part of the launch policy.
- **Done:** All paid task types report completed, paused, canceled, or failed states to D1. Computer-use and background-agent messages, including screenshots needed to restore tool context, are checkpointed locally under Windows DPAPI encryption only. On restart, the app offers Resume or Discard; computer-use resume requires fresh screen inspection and a new task credit. Account deletion clears checkpoints and invalidates in-flight writers. No task prompts or screenshots are sent to the Worker.
- **Done:** Computer-use and background-agent cards show step progress while running; the account panel clearly says when daily question/task or paid-cycle question credits return. Focused tests cover each exhaustion message; full UI behavior still needs the clean-install release check.
- **Done:** Task reservations now commit on the first streamed text or tool action, and tool-use-only continuations count toward the shared 10-step task limit. Questions still commit on first answer text. This matches the chosen charge-on-first-work rule.
- **Done:** The app sends the selected model choice to the Worker so Pro Auto costs 3 credits even when the router chooses Haiku; explicit Haiku costs 1. Worker rejects a mismatch between a forced model choice and the model actually sent.
- **Done:** Public plan copy now spells out weighted question credits, UTC limits, task caps, no overages, cancellation timing, and the actual hands-free wake-phrase confirmation data flow. It no longer claims that no audio leaves the PC before wake-phrase confirmation.
- **Done:** Signed-in account balances refresh in the background after a normal question, walkthrough task start/resume, computer-use task, or background-agent task, so an open panel can show the latest server balance without delaying the response.
- **Done:** The owner can pause/resume new Claude requests from `/admin`; paused requests fail before credit reservation.
- **Done:** The Worker records Anthropic token/cache/web-search usage and estimates cost, ElevenLabs speech characters and estimated cost, and AssemblyAI streaming duration reported by the desktop app. A per-Pro-cycle combined $10 reservation/settlement gate is enforced across the three providers; customer account data remains credits-only with a generic allowance-exhaustion message. `/admin` shows total provider cost for the UTC month, provider breakdown, unreported AssemblyAI token sessions, per-user provider usage/cost and budget used/reserved/remaining, and owner alert delivery history. Per-Pro-user contribution is shown as $19 less estimated provider cost only; it excludes fees, taxes, infrastructure, refunds, and unreported usage. Daily Resend alerts notify the owner at configured estimated monthly spend thresholds and on repeated errors. These app-side estimates still need invoice reconciliation, provider-console alerts, and checks against actual service bills. Interrupted streams may be partial; a direct AssemblyAI session or unreported/late usage can overshoot the allowance.
- **Done:** Pro is now listed at $19/month across the desktop panel, public website, owner MRR estimate, and release docs. The production/test Stripe monthly Price ID must be recreated or selected at $19 before checkout can be enabled.
- **Verified:** Worker suite passes 71 tests after adding the scheduled owner-email spend/error notifications, idempotent alert state, delivery retry, and admin alert history; full Python suite passes 381 tests, including analytics privacy, encrypted checkpoint recovery, task resume, fresh-screen context, account-deletion invalidation, and allowance-exhaustion messages. `git diff --check` is clean. Wrangler production and staging dry-run bundles both build successfully; deployment remains unverified because this checkout uses placeholder D1 IDs and no production credentials.

### P0 — credits, subscriptions, and account correctness

- Finish edge-case coverage for grant/reserve/commit/refund behavior and verify 12-month cleanup against a production D1 backup.
- Exercise failed payments, cancellation-at-period-end, unpaid/canceled status, refunds, and out-of-order events in Stripe test mode. The webhook inbox and daily subscription reconciliation are implemented, but require live test-mode validation.
- Verify retries, cancellation, duplicate request IDs, and concurrent reservations/steps end to end.
- Configure `ADMIN_EMAILS` with the owner email(s) before using `/admin`; without it, all admin access is denied. Provider costs are estimates and need invoice reconciliation and alerts; operational error events are visible in the dashboard. There is no automatic spend cap by policy.
- Exercise session revocation and account deletion in the full desktop + Stripe test-mode flow, including active background task shutdown and cancellation failure handling.
- Verify task progress and allowance-exhaustion wording in the clean installer; code and focused unit coverage are implemented.
- Configure Stripe Tax, product tax category and registrations; set the reviewed country allowlist. The Worker gates checkout by Cloudflare request country, but launch verification must check that this policy matches actual billing-address country behavior. Ensure live product/price and webhook configuration match $19 USD monthly.

### P0 — production launch setup

- **Production setup progress (2026-11-19):** Cloudflare CLI is authenticated; production D1 was created in APAC and migrations `0001` through `0009` were applied. Production secrets include `SESSION_SIGNING_SECRET` (rotated on 2026-11-19), `ANTHROPIC_API_KEY`, `ASSEMBLYAI_API_KEY`, `ELEVENLABS_API_KEY`, and `RESEND_API_KEY`. Secret values are intentionally not recorded here. Production Stripe live credentials, Stripe Tax/country approval, verified email sender, and release deployment remain pending.
- **Stripe staging progress (2026-11-19):** A separate APAC D1 database was created for staging and migrations `0001` through `0009` were applied. A Stripe Test-mode Spooky Pro `$19/month` Price ID is configured only in `worker/wrangler.staging.toml`. The restricted Stripe test key and a separate staging `SESSION_SIGNING_SECRET` are uploaded; the Stripe Test-mode Customer Portal is configured for payment-method updates, invoice history, and end-of-period cancellation. Staging Worker code deployment, Stripe test webhook and signing secret, tax/country test configuration, and end-to-end payment/credit checks remain pending.
- **Email domain blocker:** The owner does not currently have a custom domain. A Gmail address cannot be used as the production Resend sender. The free `onboarding@resend.dev` sender is for testing only. The no-cost fallback is a free EU.org subdomain; its request requires DNS/nameserver setup and human approval that can take days, and EU.org asks small commercial sites to use it only as a last resort. The owner chose to defer this domain setup until after Stripe. Public email-code sign-in remains blocked until a sender domain is verified. See [EU.org registration](https://nic.eu.org/register.html) and [commercial-use policy](https://nic.eu.org/policy.html).
- Finish production configuration: verified Resend sender/domain, Stripe live product/price/key/webhook/portal, and provider billing/usage alerts.
- Configure daily D1 backups and complete a restore drill. Set up Worker/provider error and spend alerts plus per-user cost reporting and the internal $10 Pro-cycle allowance.
- Supply the support email/form and publish reviewed privacy, terms, billing/cancellation, and refund pages. Update inaccurate website copy and Pro pricing/feature details.
- Set up the signing provider and sign the executable and installer. Update the version, create `release.env`, build the installer, and verify it contains no API keys.
- Release the app and Worker together so account enforcement cannot strand older builds. Publish `SpookySetup.exe`, verify the download link, and document manual updates.

### P0 — verification before opening sales

- Run the Python and Worker suites.
- In Stripe test mode, verify signup, first payment, renewal grant exactly once, failed payment/retry, cancellation at period end, portal actions, refund handling, deletion, and webhook replay/out-of-order recovery.
- Verify limits at boundaries and under concurrent requests: 150 Pro question credits/cycle, 20/day, 5 tasks/cycle, 1/day, 10 steps/task, Free 30/month/5/day, and exhausted-credit behavior.
- Verify model weighting and response-length behavior, credit refunds before first output, no charges after upstream pre-output failure, and no duplicate charges/grants on retries.
- Install on a clean Windows machine; test sign-in, voice, typed questions, captions, Free/Pro usage display, billing return, supervised computer use, update by rerunning installer, and uninstall.
- Observe provider cost per account and overall spend during controlled rollout; revisit the limits and weighting if measured costs threaten margin.

## Deferred after v1

- Auto-update, annual billing, credit top-ups, free task credits, broader tax-country availability, and any Pro trial.
- Features outside the first paid workflow (for example app connectors, full-document reading, routines, and a Home/chat window) unless customer feedback makes one launch-critical.

## Known commercial assumption to validate

At the currently listed ElevenLabs Flash/Turbo rate of $0.05 per 1,000 characters, 150 answers averaging 600 characters would be about $4.50 in TTS alone; Claude, transcription, payment fees, taxes, tasks, and infrastructure are additional. Provider pricing changes, and actual answer lengths vary, so measure bills before raising allowances. See [ElevenLabs API pricing](https://elevenlabs.io/pricing/api), [Anthropic model pricing](https://platform.claude.com/docs/en/about-claude/pricing), and [AssemblyAI pricing](https://www.assemblyai.com/pricing/).
