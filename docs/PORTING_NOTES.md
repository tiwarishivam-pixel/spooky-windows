# Porting notes: Clicky (Swift, macOS) → Spooky for Windows (Python)

Source: [farzaa/clicky](https://github.com/farzaa/clicky) as of 2026-10-21 (the April 27, 2026 open-source snapshot). That is the open-source version; the newer HeyClicky features (agent mode, dictation, memory) are closed-source and are not in it.

## Swift file → Python file

| Swift (macOS) | Python (Windows) | Notes |
|---|---|---|
| `leanring_buddyApp.swift` | `spooky/__main__.py` | Tray-only app; opens the panel on first launch |
| `CompanionManager.swift` | `spooky/core/companion_manager.py` | Same state machine, pipeline, onboarding, transient mode |
| `MenuBarPanelManager.swift` | `spooky/ui/tray_icon.py` + `companion_panel_window.py` | Menu bar icon → tray icon; NSPanel → Qt popup (click outside closes it) |
| `CompanionPanelView.swift` | `spooky/ui/companion_panel_window.py` | Every section ported; see "Panel" below |
| `OverlayWindow.swift` | `spooky/ui/buddy_overlay_window.py` | Follow, waveform, spinner, bezier flight, rotation, scale pulse, bubbles, welcome |
| `CompanionResponseOverlay.swift` | (not needed) | The original hides response text too (spinner only); bubble drawing lives in the overlay |
| `CompanionScreenCaptureUtility.swift` | `spooky/screen/screen_capture.py` | ScreenCaptureKit → `QScreen.grabWindow`; same 1280 px JPEG, labels, cursor screen first |
| `GlobalPushToTalkShortcutMonitor.swift` | `spooky/voice/push_to_talk_shortcut_monitor.py` | CGEvent tap → pynput hook; ctrl + option → ctrl + alt |
| `BuddyDictationManager.swift` | `companion_manager.py` + `voice/microphone_capture.py` | Push-to-talk session, audio level, keyterms |
| `BuddyAudioConversionSupport.swift` | `voice/microphone_capture.py`, `openai_upload_provider.build_wav_file_bytes` | sounddevice delivers 16 kHz PCM16 directly |
| `BuddyTranscriptionProvider.swift` | `voice/transcription/transcription_provider.py` | Same fallback order |
| `AssemblyAIStreamingTranscriptionProvider.swift` | `voice/transcription/assemblyai_streaming_provider.py` | Same v3 params, turn merging, ForceEndpoint, 1.4 s grace, partial-transcript fallback |
| `OpenAIAudioTranscriptionProvider.swift` | `voice/transcription/openai_upload_provider.py` | Same: buffer, WAV upload, language en, keyterm prompt |
| `AppleSpeechTranscriptionProvider.swift` | `voice/transcription/windows_speech_provider.py` | Apple Speech → Windows WinRT SpeechRecognizer |
| `ClaudeAPI.swift` | `spooky/ai/claude_vision_client.py` | Hand-written SSE → official `anthropic` SDK streaming; TLS warmup kept |
| `ElevenLabsTTSClient.swift` | `spooky/voice/elevenlabs_tts_client.py` | MP3 + AVAudioPlayer → raw PCM played through a sounddevice output stream (`voice/speaker_output.py`, which turns Spooky down while the user talks over it) |
| `ClickyAnalytics.swift` | `spooky/core/analytics.py` | Same event names; optional PostHog with a random install ID and content-free event properties |
| `WindowPositionManager.swift` | `spooky/core/windows_permissions.py` | Only the microphone needs a permission on Windows |
| `AppBundleConfiguration.swift` | `spooky/core/app_configuration.py` | Info.plist keys → `.env` |
| `DesignSystem.swift` | `spooky/ui/design_system.py` + panel style sheet | Only the tokens the UI uses |
| `worker/src/index.ts` | `worker/src/index.ts` | Same routes + `/v1/messages`, beta header, query forwarding, optional app secret |
| `OpenAIAPI.swift` | not ported | Nothing in the Swift app calls it |
| `ElementLocationDetector.swift` | not ported | Nothing in the Swift app calls it; pointing uses the `[POINT]` tag |
| Microphone-button dictation in `BuddyDictationManager` | not ported | Defined but never called by any UI in the Swift app |
| Sparkle updater, `appcast.xml`, `scripts/release.sh` | not ported yet | macOS release tooling; Windows packaging is a roadmap item |
| Xcode tests (`leanring-buddyTests`) | `tests/` | The Swift tests were empty templates; the Python tests are real |

## Feature parity checklist

| Feature | Status |
|---|---|
| Push-to-talk with a global modifier shortcut | ✅ ctrl + alt (configurable) |
| Live waveform while talking, driven by mic level | ✅ |
| Spinner while thinking | ✅ |
| Live streaming transcription (AssemblyAI) with keyterms | ✅ |
| OpenAI and local transcription fallbacks | ✅ (local = Windows speech) |
| Screenshots of every monitor, cursor screen marked "primary focus" | ✅ |
| Spooky's own windows excluded from screenshots | ✅ |
| Claude vision, streaming, 10-exchange conversation memory | ✅ |
| Model picker | ✅ Sonnet 5.5 / Haiku 5.5 (see Rulings) |
| Spoken replies (ElevenLabs) | ✅ |
| System-voice fallback when the AI fails | ✅ Windows SAPI |
| Pointing with `[POINT:x,y:label:screenN]`, multi-monitor | ✅ |
| Bezier flight, rotation along the curve, scale pulse, "right here!" bubble, fly back | ✅ |
| Return flight cancels when the mouse moves more than 100 px | ✅ |
| New question interrupts the current reply, speech and pointing | ✅ |
| Show/hide Spooky toggle + transient mode | ✅ |
| Panel: status, intro copy, email + Start, permissions, toggle, speech provider, model, feedback, quit, replay onboarding | ✅ |
| Live permission polling (every 1.5 s) | ✅ microphone |
| Onboarding: welcome bubble → intro video (fades) → demo at 40 s → "press ctrl + alt and introduce yourself" (10 s) | ✅ |
| Onboarding music at 30%, fade after 90 s | ✅ (bring your own file) |
| Push-to-talk ignored while the onboarding video plays | ✅ |
| Analytics events | ✅ (your own PostHog) |
| API keys kept off the client via the Cloudflare worker | ✅ |

## Rulings (decisions made during the port)

1. **Python + PySide6, not TypeScript/Electron.** The next goal is letting Spooky act on the PC, and Python has the strongest Windows automation libraries (UI Automation, pywinauto, pyautogui). Qt also gives click-through, always-on-top, capture-excluded windows with little code.
2. **Models: Sonnet 5.5 (default) and Haiku 5.5. No Opus option.** The original offered Sonnet and Opus. The owner set Sonnet as the cost ceiling. Adding Opus is one line in `AVAILABLE_CLAUDE_MODELS`.
3. **Claude effort `low` by default.** Voice replies need low latency. Raise `SPOOKY_CLAUDE_EFFORT` if pointing accuracy is poor.
4. **Server-side refusal fallback (`fallbacks: "default"`) is on for Sonnet 5.5.** If a safety classifier declines a request, the API retries it on a fallback model inside the same call.
5. **Direct mode is added next to proxy mode.** The original only supported the worker. Direct mode lets you run on your own PC with just a `.env`.
6. **The worker gets an optional app secret.** Without it, anyone who finds the worker URL can spend your credits. That was true of the original too.
7. **Nothing is sent to the original author's services.** The FormSpark email endpoint, the PostHog project and the "DM Farza" link were his. They are replaced by optional settings of your own (`SPOOKY_EMAIL_SIGNUP_URL`, `POSTHOG_API_KEY`, `SPOOKY_FEEDBACK_URL`). The email step is hidden when no signup URL is set.
8. **Onboarding video defaults to the original's hosted intro.** It is set in `.env` (`SPOOKY_ONBOARDING_VIDEO_URL`). It shows the Mac app and says "control + option", so replace it before shipping to anyone.
9. **The onboarding music file is not included.** The original bundles a copyrighted game soundtrack (`ff.mp3`). Point `SPOOKY_ONBOARDING_MUSIC_PATH` at your own track.
10. **The intro copy is rewritten in a neutral voice.** The original text was the author's personal note.
11. **Push-to-talk cancels when a non-shortcut key is pressed while held.** This avoids hijacking other ctrl + alt shortcuts. It is new behaviour, needed on Windows where ctrl + alt combinations are common.
12. **Mic audio is buffered while the websocket opens.** The first words of a sentence are not dropped.

## Windows differences to know

- **Microphone:** Settings > Privacy & security > Microphone > "Let desktop apps access your microphone" must be on. The panel shows its state and links to the page.
- **Windows speech fallback:** needs Settings > Privacy & security > Speech > "Online speech recognition" turned on.
- **Hiding from capture:** `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` needs Windows 10 version 2004 or later.
- **Ctrl + Alt = AltGr** on some keyboard layouts. If that clashes, set `SPOOKY_PUSH_TO_TALK=ctrl+shift` or similar.
