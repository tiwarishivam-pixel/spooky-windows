# Releasing Spooky for Windows

The website's download buttons link to
`https://github.com/tiwarishivam-pixel/spooky-releases/releases/latest/download/SpookySetup.exe`.
GitHub serves that address from the newest release of the public `spooky-releases` repository, so
releasing means building `SpookySetup.exe` and attaching it to a new release there. The app's own
code stays private in `spooky-windows`.

## What the installer does

- Installs for the current user only, with no admin prompt, into `%LOCALAPPDATA%\Programs\Spooky`.
- Adds a Start menu shortcut, and an optional "Start Spooky when I sign in to Windows" entry (off by default).
- Registers a normal uninstaller under Settings > Apps. Uninstalling removes the program folder, the
  shortcut and the sign-in entry, and keeps `%LOCALAPPDATA%\SpookyWindows` (preferences, log, the
  downloaded "hey spooky" model), so a reinstall picks up where the user left off.
- Installing a new version over an old one stops a running Spooky first and replaces the whole program.
- Puts the licence notices of everything bundled in `%LOCALAPPDATA%\Programs\Spooky\licenses`.

The installed app holds no API key and never reads a `.env`. It reaches Claude, AssemblyAI and
ElevenLabs only through the Cloudflare Worker in `worker/`, whose address is baked in at build time
from `release.env`. The build refuses any setting in `release.env` other than the public ones listed
in `release.env.example`, and fails if a `.env` file or any API key from your `.env` ends up in the bundle.

## One-time setup

1. **Python 3.12** with the `py` launcher (the same one used for development).
2. **Inno Setup 6**: `winget install --id JRSoftware.InnoSetup -e`, or the installer from
   https://jrsoftware.org/isdl.php. The build script finds it in the usual install folders.
3. **Deploy the worker** and note its address (`https://spooky-proxy.<your-account>.workers.dev`).
   The worker, not the app, picks Spooky's voice: `ELEVENLABS_VOICE_ID` in `worker/wrangler.toml`.
   It is set to Jessica, a premade voice the free ElevenLabs plan can use; a library voice needs a
   paid plan, or speech fails. Also set `SPOOKY_APP_SECRET` to a long random value, and put the same
   value in `release.env` as `SPOOKY_WORKER_APP_SECRET`: the worker's address is inside the installer,
   and without the secret anyone who finds it could spend your API credits. It can still be read out
   of the installed files, so it only stops casual abuse; per-user accounts are the real protection
   (see "Turning on accounts and payments").

   ```bash
   cd worker
   npm install
   npx wrangler secret put ANTHROPIC_API_KEY
   npx wrangler secret put ASSEMBLYAI_API_KEY
   npx wrangler secret put ELEVENLABS_API_KEY
   npx wrangler deploy
   ```

   Run these in a real terminal. With its input or output redirected, wrangler refuses your sign-in
   and asks for a `CLOUDFLARE_API_TOKEN` instead. A new Cloudflare account also has to pick its free
   `workers.dev` subdomain once, on the dashboard page `wrangler deploy` links to.

4. **Release settings**: copy `release.env.example` to `release.env` (git-ignored) and set
   `SPOOKY_WORKER_URL` to the worker's address. Set `SPOOKY_SUPPORT_EMAIL` and `SPOOKY_FEEDBACK_URL`
   to the owner's support address and feedback form before the public build; other settings are optional.
5. **Public releases repository**: create `tiwarishivam-pixel/spooky-releases` as a public
   repository with just a README (`gh repo create tiwarishivam-pixel/spooky-releases --public --add-readme`).

## Turning on accounts and payments

Until this is done, the live worker has no per-user account limits: every install spends your API credits.

**The order matters.** A worker with accounts refuses every request without a session, and copies
of Spooky from before accounts (0.1.1 and older) can't sign in, so they stop answering the moment
it is deployed. Build and test the new installer first (against a local worker, or a second worker
with another `name`), then deploy the worker and publish the release together.

1. **Set up provider billing and usage alerts** in Anthropic Console, ElevenLabs and AssemblyAI.
   Pro has a combined internal $10 provider-cost allowance per paid billing cycle. This uses app-side
   estimates and can overshoot due to in-flight or unreported usage; keep provider-console alerts enabled.
   Customers see only their Spooky credits and a generic included-usage message. The owner can review
   provider cost and budget state in `/admin`.
2. **Sign-in email.** Create a Resend account, verify a domain you own, and create an API key. Put
   the From address in `SIGN_IN_EMAIL_FROM` in `worker/wrangler.toml`.
3. **Payments.** In Stripe's live mode create the product "Spooky Pro" with a $19 USD monthly price, and
   put its `price_...` ID in `STRIPE_PRO_PRICE_ID`. Create a restricted `rk_live_` key with write
   access to Customers, Checkout Sessions and Customer Portal sessions, and read access to
   Subscriptions. Turn on the Customer Portal. Add a webhook endpoint at `<worker>/stripe/webhook` for
   `checkout.session.completed`, `checkout.session.async_payment_succeeded`,
   `customer.subscription.created`, `.updated`, `.deleted`, `.paused` and `.resumed`, plus `invoice.paid` and
   `invoice.payment_failed`, and note its `whsec_` signing secret. `invoice.paid` grants monthly credits, so do not omit it.
   Enable Stripe Tax, set the SaaS product tax category, complete required tax registrations, and
   review the legal countries before selling. Only then set `STRIPE_TAX_ENABLED = "true"` and put the
   approved ISO alpha-2 codes in `STRIPE_ALLOWED_COUNTRIES` (for example, `US,CA`). Checkout remains
   disabled if either setting is missing. The Worker also denies Checkout requests whose Cloudflare
   source country is outside that list; verify cases where a user's source and billing countries differ.
   (Without Stripe the worker still runs: everyone is on the free plan and Upgrade says it isn't set up.)
4. **Database and secrets**, in a real terminal, pasting each value when asked:

   ```bash
   cd worker
   npx wrangler d1 create spooky-accounts
   ```

   Paste the `database_id` it prints into `wrangler.toml`, then:

   ```bash
   npm run migrate:remote
   npx wrangler secret put SESSION_SIGNING_SECRET
   npx wrangler secret put RESEND_API_KEY
   npx wrangler secret put STRIPE_SECRET_KEY
   npx wrangler secret put STRIPE_WEBHOOK_SECRET
   ```

   Set `ADMIN_EMAILS` to the comma-separated owner email allowlist. Keep it empty until the intended
   admin addresses are confirmed; an empty value denies `/admin` access.

   `SESSION_SIGNING_SECRET` is any long random string, for example from
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Changing it later signs everyone out.
5. **Raise the version and build the installer** (see "Each release"), and test signing in with it.
6. **Go live together**: `npx wrangler deploy`, then publish the release straight away.

What each kind of request costs is in `AGENTS.md`, along with the limits on Pro.

## Each release

1. Raise `version` in `pyproject.toml`. It becomes the version of `Spooky.exe`, of the installer and
   of the entry in Settings > Apps.
2. Optional: to ship the offline "hey spooky" model inside the installer instead of downloading it on
   first launch, put the unpacked model folder in `models\` (git-ignored) before building.
3. Build:

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\build_installer.ps1 -FreshVenv
   ```

   This makes a clean build venv in `build\venv` with only the runtime packages from
   `requirements.txt` plus PyInstaller, freezes Spooky with `scripts\spooky.spec` into
   `build\dist\Spooky`, checks it for keys, collects the licence notices and compiles
   `scripts\spooky_installer.iss` into `dist\SpookySetup.exe`. `-FreshVenv` makes sure nothing left
   over from an older `requirements.txt` is bundled; leave it out for quicker test builds.
   For the launch build, copy `artifact-signing-metadata.example.json` to the ignored local file
   `artifact-signing-metadata.json`, fill in your Azure Artifact Signing endpoint/account/profile,
   install the Windows SDK and Artifact Signing client tools, and sign in with `az login`. Then add
   `-Sign` to the build command. The build signs and verifies `Spooky.exe`, the installer, and the
   generated uninstaller. It fails if signing inputs or Azure identity access are unavailable.
4. Test the installer, ideally on a PC that has never had Python or Spooky (Windows Sandbox works):
   install it, start Spooky from the Start menu, check the tray icon, ask a question with ctrl + alt,
   turn on hands-free mode, then uninstall it from Settings > Apps. `%LOCALAPPDATA%\SpookyWindows\spooky.log`
   should say `Spooky running (worker proxy mode)`.
5. Publish it. The asset must be named exactly `SpookySetup.exe`:

   ```bash
   gh release create v0.1.0 dist/SpookySetup.exe --repo tiwarishivam-pixel/spooky-releases --title "Spooky 0.1.0" --notes "What's new in this version"
   ```

   Don't mark it as a pre-release or draft: `releases/latest` skips those.

   If GitHub answers HTTP 500, `gh` discards the draft and the upload with it; it cleared up within
   minutes the first time. Retry, or do it in steps so an error can't lose the upload:
   `gh release create --draft`, then `gh release upload`, then `gh release edit --draft=false --latest`.
6. Open the website's download link and check that it downloads the new version.

People who already have Spooky update by downloading and running the new `SpookySetup.exe`.

## Code signing and the SmartScreen warning

Signing identifies the publisher and reduces the "Unknown publisher" warning, but a new identity
may still receive SmartScreen warnings while reputation builds. Azure Artifact Signing (formerly
Trusted Signing) needs account/profile setup, identity validation, the Windows SDK SignTool, the
Artifact Signing client tools, and Azure authentication. Public Trust eligibility depends on the
signer's country and business type; verify it before paying or starting identity validation.

The build script handles the signing steps. After the owner completes Azure setup, creates the local
ignored metadata file, and signs in with `az login`, run:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_installer.ps1 -FreshVenv -Sign
```

With `-Sign`, the script signs and verifies `Spooky.exe`, then Inno Setup signs the installer and its
generated uninstaller. The signing metadata example is in
`artifact-signing-metadata.example.json`; the local `artifact-signing-metadata.json` is git-ignored.
The unsigned build remains useful for local testing, but do not publish it as the launch installer.
