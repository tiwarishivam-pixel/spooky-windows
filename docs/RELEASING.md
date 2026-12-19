# Releasing Spooky for Windows

The [download page](../website/index.html) points to `https://github.com/tiwarishivam-pixel/spooky-windows/releases/latest/download/SpookySetup.exe`. It requires a public release with this exact asset name. Repository visibility and publishing are separate owner actions.

## What the installer does

- Installs for the current user only, with no admin prompt, into `%LOCALAPPDATA%\Programs\Spooky`.
- Adds a Start menu shortcut, and an optional "Start Spooky when I sign in to Windows" entry (off by default).
- Registers a normal uninstaller under Settings > Apps. Uninstalling removes the program folder, the
  shortcut and the startup entry. App data persists. Remind users to remove their saved key before uninstalling.
- Installing a new version over an old one stops a running Spooky first and replaces the whole program.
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

1. Raise `version` in `pyproject.toml`. It becomes the version of `Spooky.exe`, of the installer and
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
6. After approval, attach `dist\SpookySetup.exe` to a release of `tiwarishivam-pixel/spooky-windows`. Verify the download link anonymously and confirm its SHA-256 against the tested installer before publishing the site.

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
