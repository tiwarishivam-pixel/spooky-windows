# Releasing Spooky for Windows

The [public site](https://tiwarishivam-pixel.github.io/spooky-releases/) downloads `SpookySetup.exe` from the latest release of `tiwarishivam-pixel/spooky-releases`. Keep the source project private.

## What the installer does

- Installs for the current user only, with no admin prompt, into `%LOCALAPPDATA%\Programs\Spooky`.
- Adds a Start menu shortcut, and an optional "Start Spooky when I sign in to Windows" entry (off by default).
- Registers a normal uninstaller under Settings > Apps. Uninstalling removes the program folder, the
  shortcut and the startup entry. App data persists. Remind users to remove their saved key before uninstalling.
- Close Spooky before upgrading a legacy installation. Automatic updates wait for Spooky to exit cleanly, preserve startup settings and reopen it after installation.
- Puts the licence notices of everything bundled in `%LOCALAPPDATA%\Programs\Spooky\licenses`.

The installer includes only public settings. Each person saves their own key after installing. No domain, login service or hosted backend is needed. Never embed a key in the site, installer or release settings.

## Isolated test build

The [manual Windows workflow](../.github/workflows/windows-installer.yml) runs on a fresh Windows runner. It builds the unsigned installer, runs offline tests, silently installs into a temporary directory and calls `Spooky.exe --check-install`. This checks the packaged libraries and the built-in speech detector without starting the microphone or downloading the Whisper model. The only artifact inside the workflow archive is `SpookySetup.exe`. It expires after seven days. The job has read-only repository access and no release step.

A successful run still needs a separate real microphone, real API and upgrade test before release.

## One-time setup

1. **Python 3.12** with the `py` launcher (the same one used for development).
2. **Inno Setup 6**: `winget install --id JRSoftware.InnoSetup -e`, or the installer from
   https://jrsoftware.org/isdl.php. The build script finds it in the usual install folders.
3. The default file is `release.env.example`. Use `-SettingsFile .\release.env` only for custom public links. Remove obsolete settings from old files first.
4. The build needs internet access to acquire Python packages. The multilingual speech model is a separate user-initiated download.

## Each release

For routine releases on the configured signing PC, increase both versions and run `.\scripts\build_installer.ps1 -Publish`. This builds, tests, signs update metadata and publishes both files together with GitHub CLI. Add `-Sign` when Azure publisher signing is configured. Use the separate build and publishing steps below when testing manually. The private GitHub workflow also checks release changes on main, without access to the publisher key.

1. Raise `version` in `pyproject.toml` and `__version__` in `spooky/__init__.py` together. This sets the version of `Spooky.exe`, of the installer and
   of the entry in Settings > Apps.
2. Optional: to ship the offline "hey spooky" model inside the installer instead of downloading it on
   first use, put only its unpacked model folder in `models\` before building.
3. Run the following in PowerShell.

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
4. In an isolated Windows profile, test a fresh install and upgrade. Check that first launch prompts for a key, typed questions work before downloading speech, an invalid replacement leaves the previous key intact, and removal blocks new Claude requests after restart. Verify screenshots on a harmless sample application.
5. Test the explicit model download, interrupted setup and retry, microphone permissions, a soft question in Hindi, captions without a matching voice and hands-free mode. Check uninstall and retained app data.
6. On the release PC run `.\scripts\sign_update.ps1 -Publish` with the GitHub CLI authenticated as the owner. This signs the final Windows installer fingerprint and publishes both assets together to a new, higher version. Without the CLI, run `.\scripts\sign_update.ps1` and attach exactly `dist\SpookySetup.exe` and `dist\update.json` to one latest public release named `vX.Y.Z`. Leave the existing assets in place. Never replace a version in place.
7. Download the two latest assets anonymously. Verify the manifest with `read_release` and call `release.matches(path)` on the downloaded EXE. Try an upgrade with an older updater-enabled installation. Check the tray version, preferences, model and startup choice after restart.

## Update trust and recovery

The release PC stores a Windows DPAPI-protected P-256 key in the ignored `.spooky-signing/update.key`. Keep a secure backup of the release environment, including the Windows profile. The encrypted file alone does not transfer to a new PC. Never expose it in source control, a log, the website or a release. The app includes only the public verification key. Before retiring a key, sign a transition release containing the next public key with the existing key. Losing access to the signing key can require a manual reinstall.

An installed 0.1.3+ copy polls `releases/latest/download/update.json` about 30 seconds after launch and every four hours. It verifies the ECDSA signature over the filename, version, size and SHA-256. Only higher stable versions are eligible. The installer is fetched from the matching version tag, staged under the user profile and verified again before execution. Failed checks leave the app running. The tray menu allows immediate checks, postponement and opt-out. To fix a bad release, publish a higher version with the correction. Source builds and CI smoke checks never update themselves.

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
The initial preview discloses that Windows publisher signing is unavailable. The update signature is independent of Authenticode. For general availability complete publisher signing before generating the update manifest.
