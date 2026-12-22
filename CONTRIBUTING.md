# Contributing to Spooky

A useful first contribution can be as small as a reproducible shortcut bug, clearer setup instructions or a test for a missed pointer target. Please follow the [code of conduct](CODE_OF_CONDUCT.md). Send vulnerabilities through the [private reporting process](SECURITY.md).

## Choose a change

1. Search [open issues](https://github.com/tiwarishivam-pixel/spooky-windows/issues) and check the [roadmap](docs/ROADMAP.md). Small fixes and documentation improvements can go straight to a pull request.
2. For a larger feature, describe a real user task, the expected result and what data the feature would need. Discuss new dependencies, cloud services, screen capture and changes to permissions before investing in an implementation.
3. Fork the repository. Create a branch from the latest `main` in your fork, such as `fix/walkthrough-pause`. Keep one problem per pull request.

## Set up a Windows checkout

Install 64-bit Python 3.12 and Git. Replace `YOUR-USERNAME` with your GitHub handle.

```powershell
git clone https://github.com/YOUR-USERNAME/spooky-windows.git
Set-Location spooky-windows
git remote add upstream https://github.com/tiwarishivam-pixel/spooky-windows.git
git switch -c fix/walkthrough-pause
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Use the Python executable inside the virtual environment. No activation or permanent PowerShell policy change is needed. Check your [commit email](https://docs.github.com/en/account-and-profile/how-tos/email-preferences/setting-your-commit-email-address) before publishing a branch.

## Test your change

The automated suite needs neither an API key nor a microphone. Run it from the repository root in PowerShell.

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
$env:HF_HUB_OFFLINE = "1"
.\.venv\Scripts\python.exe -m pytest -q
```

Use a fresh PowerShell window for interactive tests so Qt can show the interface and model downloads can run. Quit any installed copy from the tray first. A source build can share your Windows profile's settings and saved key. Use a separate Windows test profile for setup, removal or recovery work.

```powershell
.\.venv\Scripts\python.exe -m spooky
```

A live question uses your API account and may capture all monitors. Use sample documents and close private windows. Optional development settings are documented in [.env.example](.env.example). Keep credentials out of patches, fixtures, screenshots and console output.

| Area | Start with | Manual check |
| --- | --- | --- |
| Walkthroughs | [Guidance tests](tests/test_walkthrough.py) | Move a sample window between displays, pause and resume. |
| Teaching | [Lesson studio tests](tests/test_lesson_studio.py) | Select a 3D part, add a pen stroke, close and replay the lesson. |
| Speech | [Voice pipeline tests](tests/test_voice_pipeline.py) | Check release-to-submit, cancellation and a missing microphone. |
| Key handling | [Setup tests](tests/test_personal_setup.py) | Verify an invalid replacement preserves the prior key. |
| Updates | [Updater tests](tests/test_updates.py) | Use fixtures. Leave production signing and publication to the maintainer. |
| Website | [Site guide](website/README.md) | Check the demo, keyboard navigation and installer links. |

To run one file, append its path to `python -m pytest -q` using the virtual environment above. For docs-only work, preview the rendered Markdown and check relative links. The [Windows workflow](.github/workflows/windows-tests.yml) runs the suite on pull requests.

## Engineering rules

- Use descriptive names and keep Qt UI work on the main thread. Dispatch background results through `MainThreadInvoker`. Reject stale callbacks after cancellation or a newer question.
- Treat model output and remote images as untrusted data. Validate sizes and coordinates. Never execute code supplied by a lesson or turn a suggestion into automatic approval.
- Preserve user control. A walkthrough lets the user act. A task that controls the desktop must retain its consent checks and interruption path.
- Explain any change to capture scope, microphone use, storage, deletion, external services or API costs. Use fictional inputs and mocked services in tests.
- Add a regression test for fixes when practical. Keep test and runtime dependencies compatible with the Windows build. Update affected guides and preserve [license notices](docs/THIRD_PARTY_NOTICES.md).

## Submit and review

1. Inspect `git status --short`, stage only relevant paths and check `git diff --cached` and `git diff --cached --check`. Keep local settings, logs, signing keys, installers and reviewer data out of Git.
2. Commit with a short description of the behavior change. Push the branch to your fork with `git push -u origin HEAD`. Open a pull request against `tiwarishivam-pixel/spooky-windows:main`.
3. Explain how to reproduce the problem, what changed and what you tested. Call out untested cases. Attach only sanitized examples. Use a draft while the work is incomplete.
4. The maintainer reviews scope, privacy, regression coverage and Windows test results. Resolve review comments before merging. Maintainers may request a smaller change or close a proposal with an explanation.

Release version changes, signing and public installer uploads happen separately. A merge does not update installed copies. By contributing, you agree that your contribution can be distributed under the project's [MIT License](LICENSE). Submit only material you have the right to share.
