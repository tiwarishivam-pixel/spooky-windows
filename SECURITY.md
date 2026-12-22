# Security policy

## Report a vulnerability privately

[Open a private security report on GitHub](https://github.com/tiwarishivam-pixel/spooky-windows/security/advisories/new) for issues involving credentials, unintended capture, access to local data, unexpected desktop actions, unsafe model output or update verification.

If the private form is unavailable, open a [minimal contact request](https://github.com/tiwarishivam-pixel/spooky-windows/issues/new?template=help.yml) asking the maintainer to enable private reporting. Enter “Withheld for private report” in the public details. Do not describe the vulnerability or attach evidence there.

Include these details **only in the private report**.

- The version or commit, Windows build and whether you used the installer or source.
- A minimal reproduction using synthetic data and an account or machine you control.
- Expected behavior, observed behavior and the permissions required.
- Affected data or users, any known workaround and a suggested fix if available.

Never send live credentials, recovery codes, private signing material, raw user logs or screenshots of personal data. If a credential was exposed, revoke it at its provider immediately. Removing a local key or deleting a post does not revoke a credential.

## Supported versions

The maintainer targets the [latest stable Windows release](https://github.com/tiwarishivam-pixel/spooky-releases/releases/latest) and the current `main` branch. Older installers have no separate maintenance branch. Include the affected version even if you cannot reproduce on the latest build.

## How reports are handled

The maintainer reviews the report privately, requests additional details where needed and coordinates a fix and disclosure with the reporter. Wait for coordination before publishing reproduction details. Report routine setup problems through [support](SUPPORT.md).

## Trust boundaries

- Ordinary questions can send screenshots from **all monitors** to Anthropic. Pause guidance before opening sensitive content. Screen guidance and permissioned desktop control are separate modes.
- Windows protects the local API key with DPAPI. This does not secure a compromised Windows session. Consult the [storage guide](docs/ARCHITECTURE.md#stored-data-and-trust-boundaries) before sharing diagnostics.
- Use only [official releases](https://github.com/tiwarishivam-pixel/spooky-releases/releases). The updater checks a signed manifest and the installer digest. Windows publisher signing is separate. Never install a binary from an issue comment, a pull request or an unsolicited message.
- Pull requests run with read-only repository contents and no release credentials. The maintainer signs releases outside contributor workflows.
