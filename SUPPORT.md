# Getting help with Spooky

Use the [setup guide](README.md#install-and-ask-your-first-question) for first use. If you think private data was exposed or an action ran without consent, follow the [security policy](SECURITY.md).

## Installation and updates

- Download [SpookySetup.exe](https://github.com/tiwarishivam-pixel/spooky-releases/releases/latest/download/SpookySetup.exe) on 64-bit Windows 10 (2004+) or Windows 11. The source archives do not contain an installer.
- Spooky 1.3.0 has a signed update manifest but lacks a Windows publisher certificate. Check the download origin and compare the SHA-256 value with the one on the [matching release](https://github.com/tiwarishivam-pixel/spooky-releases/releases). Stop if the values differ. Keep Windows security settings enabled.
- Right-click the blue triangle near the clock to see the installed version or check for updates. Check hidden icons if necessary. Versions before 0.1.3 need a one-time manual upgrade.
- To uninstall, remove your saved key from Spooky first and then use Windows Settings → Apps. Local settings and models remain. Review the [storage locations](docs/ARCHITECTURE.md#stored-data-and-trust-boundaries) before removing any personal files.

In PowerShell, change the path if your browser used another download folder.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath "$HOME\Downloads\SpookySetup.exe"
```

## Key and billing

Use **Verify and save** in the tray. If verification fails, check connectivity, key status and available API balance in your Anthropic account. Never paste a key in a report. **Remove** clears the local copy. Revoke a leaked key at the provider.

## Shortcuts and speech

1. Try tapping **Ctrl twice** to type. If this works, the speech model is optional for your current task.
2. For voice, download the speech model, check Windows microphone permissions for desktop apps and choose **Test microphone**. The five-second test runs locally. Turn on **Show transcripts and captions** to see the result.
3. Hold **Ctrl + Alt** while asking and release to submit. Other simultaneous keys can cancel recording. The **Ctrl three times** shortcut toggles hands-free mode, which uses a separate English wake model.
4. If recognition works but you hear nothing, check Windows output and installed voices. Try captions or use an available English voice. See [speech limitations](docs/CAPABILITIES.md#voice-and-keyboard).

## Guidance and lessons

Ask for a specific destination in a visible app. If the pointer drifts, pause with **Esc**, bring the target window to the front and ask to continue. For a lesson, request a whiteboard or model explicitly. When reporting a misplaced pointer, include each monitor's scaling and the active application. Recreate the issue on an empty test document.

## Still stuck?

[Ask a question](https://github.com/tiwarishivam-pixel/spooky-windows/issues/new?template=help.yml), [report a bug](https://github.com/tiwarishivam-pixel/spooky-windows/issues/new?template=bug.yml) or [suggest a feature](https://github.com/tiwarishivam-pixel/spooky-windows/issues/new?template=feature.yml). Include only the relevant redacted error text. Omit full logs, account details, screenshots of your desktop and private audio.
