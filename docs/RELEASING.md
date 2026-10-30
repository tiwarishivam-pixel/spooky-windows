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
   of the installed files, so it only stops casual abuse; per-user accounts are the real protection.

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
   `SPOOKY_WORKER_URL` to the worker's address. The other settings are optional; read the comments
   (by default the example turns the onboarding video off, since the original one says "Clicky").
5. **Public releases repository**: create `tiwarishivam-pixel/spooky-releases` as a public
   repository with just a README (`gh repo create tiwarishivam-pixel/spooky-releases --public --add-readme`).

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

An unsigned installer downloaded from the internet makes Windows show "Windows protected your PC"
with "Unknown publisher"; people have to click "More info" and then "Run anyway". Signing the files
is how to remove that. **Azure Trusted Signing** is Microsoft's own signing service and the cheapest
way to do it (a monthly subscription, no hardware token):

1. In the Azure portal, create a Trusted Signing account, complete identity validation for yourself
   or your company, and create a certificate profile. Check Microsoft's current eligibility rules
   for individual developers and organisations before you start.
2. Install the signing tools on the build PC: the Windows SDK's `signtool.exe` and Microsoft's
   Trusted Signing client (`Microsoft.Trusted.Signing.Client`), and sign in with `az login`.
3. Sign `build\dist\Spooky\Spooky.exe` after the PyInstaller step, then let Inno Setup sign the
   installer and the uninstaller: add `SignTool=trustedsigning` and `SignedUninstaller=yes` to the
   `[Setup]` section of `scripts\spooky_installer.iss`, and pass the command to ISCC, for example
   `/Strustedsigning="signtool.exe sign /v /fd SHA256 /tr http://timestamp.acs.microsoft.com /td SHA256 /dlib <path to Azure.CodeSigning.Dlib.dll> /dmdf <path to metadata.json> $f"`.

Signed files show your verified name instead of "Unknown publisher". SmartScreen also weighs how
many people have downloaded files signed by that identity, so a brand-new identity can still see
the warning for its first downloads; it goes away as the signature builds reputation.
