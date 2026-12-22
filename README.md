# Spooky for Windows

[![Windows tests](https://github.com/tiwarishivam-pixel/spooky-windows/actions/workflows/windows-tests.yml/badge.svg?branch=main)](https://github.com/tiwarishivam-pixel/spooky-windows/actions/workflows/windows-tests.yml)
[![Release](https://img.shields.io/github/v/release/tiwarishivam-pixel/spooky-releases?label=Windows)](https://github.com/tiwarishivam-pixel/spooky-releases/releases/latest)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Spooky is an open-source Windows assistant that can point to a control on your screen, teach on a whiteboard and explain a 3D model one part at a time. Ask by typing or speaking. You use your own Anthropic API key.

**[Download SpookySetup.exe](https://github.com/tiwarishivam-pixel/spooky-releases/releases/latest/download/SpookySetup.exe)** · [Website](https://getspooky.vercel.app/) · [What's new](CHANGELOG.md) · [Get help](SUPPORT.md) · [Contribute](CONTRIBUTING.md)

![Spooky's whiteboard showing a selected turbine in an interactive jet engine model alongside handwritten notes](docs/lesson-studio.png)

## Try these requests

| Ask Spooky | What to try next |
| --- | --- |
| “Show me how to pin an extension to the toolbar.” | Follow the stationary pointer and one instruction at a time. You click, type or scroll. Spooky checks the new screen before suggesting the next step. |
| “Teach me how to solve 2x + 3 = 11.” | Watch the pen work through the equation. Add notes, scrub the timeline or choose **Replay last lesson** in the tray. |
| “Explain a jet engine in 3D.” | Drag to rotate, use the wheel to zoom and select a part. Choose **Isolate** or edit a follow-up with **Ask Spooky**. |
| “Find an online diagram of the water cycle.” | Spooky looks for an eligible Wikimedia Commons image. If it cannot find one, it can draw a sketch instead. |

The screenshot uses sample content. The 3D models are simplified teaching aids. Guidance depends on the visible interface and can miss a target. See [features and limitations](docs/CAPABILITIES.md).

## Install and ask your first question

1. On 64-bit Windows 10 (2004 or newer) or Windows 11, run the [Windows installer](https://github.com/tiwarishivam-pixel/spooky-releases/releases/latest/download/SpookySetup.exe). The 1.3.0 installer lacks a Windows publisher certificate and may trigger a SmartScreen warning. See [installation help](SUPPORT.md#installation-and-updates).
2. Open the blue triangle near the Windows clock. Paste your [Anthropic API key](https://platform.claude.com/settings/keys) into the masked field and choose **Verify and save**. Spooky has no subscription. Anthropic charges your account for API use.
3. Close sensitive content on **every monitor**. Tap **Ctrl twice**, enter a question and press **Enter**. You can start typing before downloading any speech models.
4. For voice, choose **Download speech model** in the tray panel (about 486 MB). Run **Test microphone**, then hold **Ctrl + Alt** while speaking. Release to submit.

## Controls

| Shortcut | Action |
| --- | --- |
| Tap **Ctrl** twice | Open the question composer. Use ↑ or ↓ to edit a suggested follow-up. |
| Hold **Ctrl + Alt** | Ask by voice without a wake phrase. |
| Tap **Ctrl** three times | Toggle hands-free listening. The first use requires a separate English wake model of about 41 MB. |
| Hold **Ctrl + Win** | Dictate into the focused text field. |
| **Esc** | Dismiss the composer, pause guidance or stop computer control. |

Say “continue” to resume a walkthrough or “just tell me the steps” for written instructions. Under **Answers, voice and shortcuts**, choose an answer length or enable **Show transcripts and captions**. Captions are off by default.

## Your data and API costs

- **Screen and questions.** Anthropic receives the question, relevant context and screenshots of all connected monitors. Guidance can capture further screenshots after each action. Pause before opening passwords, messages or payment details. More steps, screenshots and web searches can increase API charges.
- **Audio.** The default build transcribes speech locally and uses installed Windows voices. Developers can opt into external speech providers. An explicit online diagram request sends a short topic to Wikimedia Commons and may include a matching image in the Anthropic request.
- **Local data.** Windows DPAPI protects the saved key and recovery checkpoints. Some settings, facts, logs and recent conversations are readable in your Windows profile. Uninstalling retains app data. Use **Remove** to forget a key locally. Revoke it at Anthropic if exposed.

Read the [data flow and storage guide](docs/ARCHITECTURE.md#stored-data-and-trust-boundaries) or [report a vulnerability privately](SECURITY.md).

## Build and contribute

Use Python 3.12 on Windows. From the repository root, run these commands in PowerShell.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m spooky
```

The tests use sample data. You can run them without an API key. The tray handles personal key setup for live use.

[Contributor guide](CONTRIBUTING.md) · [Project rules](CODE_OF_CONDUCT.md) · [Roadmap](docs/ROADMAP.md) · [Architecture](docs/ARCHITECTURE.md) · [Release process](docs/RELEASING.md)

## Updates and license

Installed copies from 0.1.3 onward check for updates on startup and every four hours while running. The app verifies a signed manifest and the installer digest. You can check manually or disable automatic updates from the tray. Earlier versions require a one-time manual upgrade.

The [MIT License](LICENSE) covers Spooky. See [third-party notices](docs/THIRD_PARTY_NOTICES.md) for upstream work and dependencies.
