# Spooky for Windows

Spooky is a Windows companion that uses your own Anthropic API key. Ask a question about the screen, circle a confusing area, or ask Spooky to guide you through a task. It can point, draw, speak and show captions.

## Get started

1. On 64-bit Windows 10 (2004+) or 11, [download SpookySetup.exe](https://github.com/tiwarishivam-pixel/spooky-releases/releases/latest/download/SpookySetup.exe) from the [Spooky site](https://getspooky.vercel.app/) and run it. This preview lacks a Windows publisher certificate. Versions before 0.1.3 require this one-time upgrade.
2. Open the blue triangle by the Windows clock. Paste your [Anthropic API key](https://platform.claude.com/settings/keys) in the masked field and choose **Verify and save**. Anthropic charges your API account for requests. Multi-step tasks, screenshots and web searches can add cost.
3. Tap **Ctrl twice** to ask a typed question immediately. For voice, choose **Download speech model** in the panel once (about 486 MB). Select automatic language detection or choose a spoken language. Choose **Test microphone** and speak softly for five seconds to see a local transcript without a screenshot or Claude request. Hold **Ctrl + Alt** to ask and release to transcribe.
4. Optional hands-free mode uses **Ctrl three times** and an additional 41 MB English wake model on first use. Say “Hey Spooky” followed by your question in your language. If the trigger misses your accent, enable **Recheck missed wake phrases locally** for a second pass on short utterances. This uses more CPU. **Ctrl + Alt** bypasses the wake phrase. Hold **Ctrl + Win** for dictation into a text field.

Transcription uses local multilingual Whisper on the CPU. Install a Hindi voice in Windows for spoken Hindi. If only an English voice is available, you can still ask in Hindi or Hinglish and Spooky requests an English answer. Local synthesis estimates word timing. Recognition and latency vary with your microphone and CPU.

Reply text and microphone test transcripts are off by default. Open **Answers, voice and shortcuts** and turn on **Show transcripts and captions** to see them. This choice also applies to typed questions, muted speakers and missing voices. Turning it off clears displayed captions. Dictation still inserts the text you requested.

## Learn on screen

Tap **Ctrl twice** or hold **Ctrl + Alt** and ask a question. [Spooky 1.2.0](https://github.com/tiwarishivam-pixel/spooky-releases/releases/tag/v1.2.0) uses the same request analysis for typed and spoken questions.

- **“Teach me to solve 2x + 3 = 11.”** A pen traces the working on a whiteboard as Spooky explains the maths. The working stays visible for eight seconds after the explanation. Try “Another example” within 90 seconds to continue.
- **“Visualize a queue.”** Spooky draws a labelled sketch above the working. The board stays in place when you scroll. Say “Just tell me the answer” to skip the board.
- **“Fetch an online diagram of the water cycle.”** The app asks Wikimedia Commons for a diagram of the topic you named. If no suitable public-domain or CC0 thumbnail loads, Spooky asks Claude to sketch it.
- **“Explain this loop with an example.”** Spooky can mark the relevant lines of code and trace a sample input. These marks work even with transcripts off.
- **“Show me message requests on Instagram.”** Spooky can guide you one click at a time, starting from your current screen. Follow the stationary pointer and blue outline. Spooky checks the next screen after you act and looks for the destination, including an empty inbox.

Follow the instruction next to **Esc to pause**. You click, type, press Enter or scroll. During guidance, your actions and screen changes can trigger fresh screenshots of all displays and additional API charges. Press **Esc** or say “stop” to pause before switching to private content or signing in. Ask “continue” to resume. To get instructions without a walkthrough, ask “Just tell me the steps.”

### In the 1.3.0 source build

- Ask **“Show me how to pin an extension to my browser toolbar.”** Follow the stationary pointer. Each step uses the latest visible interface. Spooky can switch between apps, websites, browser menus and extension popups. Ask **“Instead, show me how to…”** to change goals.
- Ask **“Explain a jet engine in 3D.”** Drag the model to rotate, use the wheel to zoom, or click a part. **Isolate** shows the selected group on its own. **Ask Spooky** opens a draft you can edit before you press Enter.
- Ask **“Solve 2x + 3 = 11 on the whiteboard.”** Use **Pen** to make your own notes. Replay, pause or scrub the visual steps. Right-click the tray icon and choose **Replay last lesson** to reopen the latest board. Replay does not make another API call.

![Spooky showing a selected turbine beside a handwritten explanation](docs/lesson-studio.png)

This Windows screenshot uses sample lesson content. Generated models are simplified teaching diagrams. See [capabilities and limitations](docs/CAPABILITIES.md).

## Automatic updates

Right-click the blue triangle by the clock to see the installed version, check now or turn automatic updates off. Spooky checks on launch and every four hours while running. It verifies a signed release manifest and the installer digest before restarting between sessions. Updates preserve your API key, settings, saved work and local models. A private source commit alone cannot change a public installation. [Publishing a new version](docs/RELEASING.md) updates both the download button and the app feed.

## Asking a follow-up

After an explanation, Spooky can suggest up to two related questions for 15 seconds. Click one to edit it, or tap **Ctrl twice** and press **↑** for the first or **↓** for the last. Press **Enter** to ask with a new screenshot or **Esc** to close the composer. Generating suggestions can add output tokens to the original answer. Displaying or editing them makes no extra request.

Open **Answers, voice and shortcuts** in the tray to turn off suggestions or pick Brief, Balanced or Detailed answers. Walkthroughs still show one step at a time. Try “ek ek step batao”, “रुको” to pause and “जारी रखो” to resume. For a permission card, say a clear “yes” or “हाँ कर दो”, or decline with “no” or “मत करो”.

## Data and control

- Questions, context and screenshots of **all monitors** go directly to Anthropic. Close private content before asking. Guided steps and approved computer actions can capture further screenshots. Stop computer control by moving the mouse or pressing Esc.
- Only an explicit request for an online diagram sends a short topic from your question to Wikimedia Commons. Keep private details out of the topic. The lookup excludes screenshots and conversation history. A matching thumbnail goes to Anthropic for that answer.
- Windows DPAPI protects the saved key for your user. **Change** replaces it after verification. **Remove** forgets the local copy. Revoke a key at Anthropic to disable it everywhere. Remove it before uninstalling, as uninstall retains local app data.
- Preferences, memory, recent conversation, walkthrough progress and speech models live in `%LOCALAPPDATA%\SpookyWindows`. Task recovery data can include screenshots and is encrypted with DPAPI. Background research results are saved in `Documents\Spooky`.
- The default app transcribes microphone audio locally. Source developers can explicitly configure cloud transcription or speech in their private `.env`. These optional providers have their own costs and data policies.

## Run from source

Use Python 3.12 on Windows. The tray panel handles setup. You can leave `.env` absent.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m spooky
.\.venv\Scripts\python.exe -m pytest
```

See [release instructions](docs/RELEASING.md), [feature status](docs/CAPABILITIES.md), [Windows architecture](docs/ARCHITECTURE.md) and [roadmap](docs/ROADMAP.md).

## License

Spooky is distributed under the [MIT License](LICENSE). See the [third-party notices](docs/THIRD_PARTY_NOTICES.md) for adapted components and dependencies.
