# Engineering guidance for Spooky for Windows

<!-- Single source of truth for AI coding agents. CLAUDE.md points here. -->

Read the [contributor guide](CONTRIBUTING.md) and [security policy](SECURITY.md) before changing the app. Keep public examples synthetic. Do not commit secrets, signing material, local diagnostics or screenshots of personal data.

## Overview

Spooky is a Windows system-tray companion built with Python and PySide6. Users set their own Anthropic key in the tray panel. Ctrl twice opens a typed question. Ctrl + Alt records speech when the local speech model is ready. Questions and screenshots of each monitor go to Claude. Replies stream back as captions, voice, pointing and drawings.

See `docs/ARCHITECTURE.md` for the Windows runtime, `docs/CAPABILITIES.md` for implementation status and `docs/THIRD_PARTY_NOTICES.md` for attribution. Preserve the bundled license texts.

## Architecture

- **App type**: tray-only Qt app (`QApplication.setQuitOnLastWindowClosed(False)`)
- **Language / UI**: Python 3.12 + PySide6 (Qt 6). QtMultimedia for the onboarding video and music
- **Pattern**: one `CompanionManager` (QObject) state machine on the Qt main thread. Background threads (keyboard hook, audio callback, websocket, Claude request) hand work back through `MainThreadInvoker`
- **AI chat** uses the Anthropic SDK directly. The user can choose Auto, Haiku or Sonnet. `ai/model_router.py` routes quick questions to Haiku and screen questions to Sonnet. Tasks and pointing checks use Sonnet. A previous screen is retained in memory for up to ten minutes. `core/response_timing.py` logs the stages of first response.
- **Speech input** defaults to local multilingual faster-whisper small on the CPU. A five-second panel microphone check previews recognition locally without launching a question. The tray panel explicitly installs the pinned model once. PCM is normalized and transcribed when the turn ends. Language can be automatic or manually selected. Developers may select AssemblyAI, OpenAI or Windows Speech in source builds.
- **Speech output** uses Windows SAPI rendered to 22.05 kHz mono PCM, with caption-only timing if a matching voice is unavailable. The existing streaming queue, playback reference and drawings use estimated character timing for local audio. Optional ElevenLabs in source builds provides precise character timing. Captions and transcripts are opt-in, including for local speech and typed questions.
- **Screen capture**: `QScreen.grabWindow` per monitor, downscaled to 1280 px on the long edge and saved as JPEG
- **Hiding Spooky from its own screenshots**: `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` on the overlay and video windows
- **Voice input**: 16 kHz mono PCM16 in 50 ms chunks. With no particular microphone chosen, sounddevice opens the Windows default in WASAPI raw mode: on an Intel Smart Sound laptop array, Windows' audio processing delivered silence to every normal route (MME, DirectSound, WASAPI) for hours at a time while its own level meter moved, and raw mode still carried the sound. `voice/raw_microphone_conditioner.py` then does what that processing did: mixes the channels (only one of that array's two has the microphone on it), removes rumble under 130 Hz (95% of the energy; a higher cutoff made the recognizer worse), limits samples that go past full scale, and resamples. If raw mode won't open, or a microphone was chosen in the panel, the normal route is used; `SPOOKY_RAW_MICROPHONE=off` forces that. `SPOOKY_LOG_WAKE_WORD_CHECKS=on` logs what the offline recognizer heard. The shortcut comes from a pynput low-level keyboard hook. Every chunk first goes through `voice/echo_canceller.py` (WebRTC AEC3 via the `livekit` package, run locally), fed with what the speakers are playing from `voice/playback_reference.py`, so Spooky never hears itself. A recording left open can go silent without failing (an Intel Smart Sound laptop mic did after sleep: chunks kept coming, all near zero), so `MicrophoneCapture` reports a gap in its audio and the manager reopens it then, when it sends nothing for 20 s, for every push-to-talk press, and every 60 s while hands-free waits (a reopen costs about 0.3 s of audio)
- **Hands-free mode** is off initially. Triple Ctrl or the panel toggles it. The Vosk English wake model is loaded on first use and fetched then if absent. The speech detector uses an adaptive room level, voice band and pre-roll. A tentative wake match needs transcription confirmation. The optional local retry setting also checks short unmatched turns in Whisper, skips playback and requires the complete wake phrase at the start of the question. Do not send unmatched audio to a hosted provider. The English wake phrase remains a potential source of accent misses. Ctrl + Alt bypasses wake detection.
- **Response time** benefits from background warming of the local model and Claude connection. Acknowledgements are off by default. Optional echo cancellation and ducking support speaking over Spooky.
- **Element pointing**: `ai/point_tag_parser.py` parses the tag and maps screenshot pixels to Qt global logical coordinates. `ai/pointing_refiner.py` then sharpens that guess while the reply is spoken: it snaps to the real control found by Windows UI Automation (`screen/ui_automation_lookup.py`) when its name matches the label, or to the nearby control with that name when the guess landed on a neighbour, otherwise asks Claude again on a zoomed-in full-resolution crop. The buddy immediately places its stationary tip on the spot. When the content shifts, move the pointer, marker and hit test together.
- **Step-by-step walkthroughs (no step cap)**: `ai/teaching_intent.py` distinguishes app guidance from worked lessons and plain answers. A natural request to find a destination counts. A short follow-up can inherit the last completed teaching mode for 90 seconds. An explicit new lesson pauses active navigation. The status pill shows the current instruction. A type or Enter step checks the result on Enter, and a scroll step checks once the view settles. The watcher never reads typed characters. When navigation is needed, Claude's answer gives only the first step, points at it and ends with a hidden `<step>{...}</step>` record (goal, plan, instruction, target, kind, expect) that is never spoken (`ai/speech_segmenter.py` never cuts inside it). `core/walkthrough_controller.py` then rings the target on the drawing board (a ring that survives the speech ending), watches clicks with a pynput mouse hook (`screen/click_watcher.py`) and checks each against the control's exact UI Automation edges (`ai/pointing_refiner.py` now returns the control). On target, the step is logged, Spooky waits until the screen stops changing (`wait_for_screen_to_settle` in `screen/screen_change_watcher.py`) and asks Claude for the next step with only the task ledger (`ai/walkthrough_ledger.py`: goal, plan, done steps, failed attempts, current step) plus a fresh screenshot, not the conversation, so step 50 costs what step 5 does. A click elsewhere gets a "this one" nudge without an AI call; a page change, Enter after a typing step, or the user's words also move it on; Esc or "stop" pauses it. The status pill indicates active guidance. A hidden pause record also suspends monitoring for sign-in. Two consecutive page checks without input are allowed before another change pauses guidance. A completed destination uses a done record. The ledger is saved to `%LOCALAPPDATA%\SpookyWindows\walkthrough.json` after every change, so "continue" resumes after a restart
- **Circle and ask**: while the user talks (push-to-talk or hands-free), `ui/pointer_trail.py` samples the cursor and paints a trail on the drawing board, once the cursor has travelled 40 px, so a hand resting on the mouse leaves nothing. Spooky's canvases are hidden from screenshots, so `screen/screen_capture.py` also paints the trail into the downscaled JPEG (not the full-resolution copy, which zoomed pointing checks read), and the image's label says where it is. A question with a trail always goes to Sonnet on Auto. The trail clears when the answer starts
- **Typed questions**: ctrl tapped twice (`push_to_talk_shortcut_monitor.py`, after a 0.3 s wait to see that no third tap is coming) or the tray menu opens `ui/question_composer.py`, a text box near the cursor. It takes the keyboard from the app in front (Windows refuses that to a background app, so `take_foreground` in `ui/window_layering.py` joins the foreground window's input queue for a moment) and hands it back when it closes. The question goes through the same pipeline as a spoken one, and the answer respects the caption preference
- **Captions** follow the time offsets in the current speech piece, including timed reading when a matching voice is missing.
- **Per-app teaching notes**: `ai/app_teaching_notes.py` holds short notes on apps and sites including Instagram (where things live, how each is best taught). At each question `read_foreground_process_name_and_title` (`screen/screen_change_watcher.py`) reads the front window's program and title on the PC, and only the matching notes go to Claude, nothing for unknown apps and never the title. A site is matched by the end of its tab title, so a Google search for "gmail" isn't Gmail. The prompt says the screen wins when the notes disagree
- **Web search**: Anthropic's server-side `web_search_20250305` tool is offered on every question except walkthrough steps, at most 2 searches, and Claude only uses it for facts that change. Offering it doesn't slow other questions; a question that searches gets its first word in about 4 s. The newer filtering version took 11.5 s and twice the tokens, so it isn't used
- **Memory (on the PC only)**: `ai/user_memory.py`. Claude ends an answer with a hidden `<remember>` or `<forget>` tag when the user says something lasting, so memory needs no extra request. Facts are lines in `%LOCALAPPDATA%\SpookyWindows\memory.md`, read before every question so the user's own edits count; anything that looks like a password or a long number is refused. The last 10 exchanges (words only) are saved to `recent_conversation.json` and come back if under a day old. The panel opens the file and has Forget everything
- **Languages** follow the latest user question, including mixed Hindi and English. The voice language hint is separate from the screen language. Actual speech quality requires human testing.
- **Explaining visually**: Claude puts `<draw>{...}</draw>` tags right before the words they illustrate, about one mark per sentence. Everything is drawn straight on the user's own content in one ink, the buddy's blue: thin lines, curves, arrows, snug rings, clean rounded boxes, dashed tinted regions, highlighter swipes that fade after 2 s, and small filled pill labels of one to three words. A `work` shape adds a numbered line to the whiteboard on the specified side of the screen. The board stays in place while annotations follow the content. A pen traces common equations and reveals shaped text as the voice plays. A sketch contains up to 24 primitives on a 600 by 240 board. Only an explicit online diagram request with a short topic can query Wikimedia Commons. Pass only that topic, never screen data or a model-selected URL. Bounded public-domain thumbnails are supplied to Claude as untrusted references for this turn only. `ai/drawing_script_parser.py` strips the tags and records where each sat; `ui/drawing_planner.py` maps and times them, one mark after another; `ui/drawing_board.py` paints them on one click-through canvas per monitor (excluded from screenshots) as each word is spoken. Worked examples remain for eight seconds after playback, ordinary marks for 0.6 seconds. A new question clears them.
- **Interactive teaching**: A lesson can use bounded solids and spoken focus cues. Only lessons accept models. The studio renders on a background thread with no Qt objects, picks parts by visible depth and opens editable follow-up drafts. It keeps the last visual lesson in memory until replaced, cleared, signed out or quit. The tray can replay it without a request. Ordinary annotations stay click-through. Never evaluate code, request URLs or automate desktop input from lesson data.
- **Keeping answers matched to the screen**: `screen/screen_change_watcher.py` watches the window in front from the moment of the screenshot, on a background thread. Scrolling (measured by phase correlation of small GDI snapshots) or dragging the window moves the drawings and pointer with the content; switching window or page stops an answer that draws or points, wipes its marks and says the screen changed
- **Panel** includes personal key setup, answer length, follow-up suggestions, the optional speech download, language choice, the four most recent local research results, microphone, shortcut, voice speed, model choice, Windows startup and the tour.
- **Follow-ups** use the same answer stream. Strip the hidden `<suggest>` array before interpreting other tags or producing speech. Show up to two questions after playback on the Qt thread. Selecting one opens an editable draft. Only the user's Enter submits it. Cancel pending playback callbacks and dismiss suggestions when a turn is superseded.
- **Local commands** match whole utterances in English, Hindi and Hinglish. Preserve non-English words and negations, especially around permission cards and walkthrough controls.
- **First-run tour**: `core/onboarding_tour.py` and `ui/tour_card.py` guide the user through five tasks. They can say hello, ask for an explanation (drawing), circle and ask, type a question, hands-free. Each step is spoken and shown on a card near the tray, and moves on when Spooky has finished answering; the card has Next and Skip, and never takes the keyboard. Replay from the panel
- **Dictation**: holding ctrl + win (`dictation_shortcut_monitor`, a second `PushToTalkShortcutMonitor`) records through the same path as push-to-talk, and the words go into the app in front with no question to Claude. `ai/dictation_cleanup.py` takes out fillers locally; only self-corrections ("no wait") go to Haiku, and its result is thrown away if it brings in words the speaker never said. No dictated words reach the log
- **Write it for me**: asked to write or reply, Claude ends its answer with a hidden `<write>` tag, and the text goes where the cursor is. Enter is never pressed
- **Putting text into other apps**: `actions/text_insertion.py`. Real keystrokes (`SendInput`, Unicode) only go into a text field UI Automation confirms, because stray keys fire shortcuts and a typed newline can press Send. Multi-line or unconfirmed text is pasted, which does nothing where there is no field; unconfirmed text stays on the clipboard, otherwise the clipboard is restored. In terminals line breaks become spaces, so nothing runs. The window in front is noted when the user speaks; if it has changed by the time the text is ready, no keys are sent and the text waits on the clipboard
- **Doing things (`core/action_center.py`)**: Claude only asks, with hidden tags, because its reply is shaped by what's on screen; the person answers on `ui/action_card.py` cards near the tray, which Claude can't see, by click or by saying yes or no (that costs no request). `<do>`: quick actions (`actions/quick_actions.py`): web links only, apps only from the Start menu, Settings pages, media and volume; "Always allow" per kind, except media and volume, which never ask. `<drive>`: uses the computer (`core/computer_use_session.py`, `actions/computer_driver.py`, Anthropic's `computer_toolset_20260801`, Sonnet): a card states the risks and every task needs its own yes; moving the mouse, Esc or talking stops it, checked before each action; 10 steps and 18 screenshots at most; the prompt says text on screen is never an instruction and to stop before sending, paying, deleting or signing in. `<agent>`: background jobs (`core/background_agents.py`) with web tools only, no access to the screen or files, saved to `Documents\\Spooky`, with a card for Stop, Open and Try again
- **Staying out of the way**: `spooky/__main__.py` allows one copy at a time (`QLockFile`), logs crashes from any thread to `spooky.log`, and copies the Windows proxy setting into the environment for the HTTP and websocket libraries. A chosen microphone that won't open falls back to the Windows default. If the speakers are muted (`voice/speaker_state.py`), the answer shows as captions too. The buddy skips painting when nothing has changed
- **Analytics**: packaged builds only log events locally. Source builds can opt into PostHog.

### API access

`core/api_key.py` checks a user-entered key with Anthropic's model list and writes only DPAPI-protected bytes to `anthropic.key`. Removing a key stops active work. Never log key material or send it to a project backend. Frozen builds ignore developer provider keys and never read .env. Source builds can use developer credentials from an ignored .env. The website provides an installer link and never collects credentials.

Background tasks can produce Markdown or a rectangular JSON table saved as a local CSV. Keep all formula-like text inert and never overwrite earlier results. Recovery checkpoints are DPAPI protected.


### Key architecture decisions

**One small moving overlay window, not one full-screen window per monitor.** The buddy is a 380x110 click-through, always-on-top, frameless window that moves with the buddy every frame. Repainting it is far cheaper than repainting whole transparent screens, and it crosses monitors on its own.

**Every coordinate is in Qt global logical pixels.** `QCursor.pos()`, `QScreen.geometry()` and the overlay position all use Qt's DPI-independent space. Screenshot pixels are scaled with the matching `QScreen.geometry()`, so mixed-DPI multi-monitor setups map correctly. Windows has a top-left origin, so no Y flip is needed.

**Screenshots run on the main thread.** `QScreen.grabWindow` is GUI-thread only, so the response thread calls it through `MainThreadInvoker.run_and_wait`.

**Audio is buffered until the websocket is ready.** Mic chunks and control messages share one queue, so words spoken while the connection is opening are not lost, and `ForceEndpoint` is always sent after the last audio chunk.

**Push-to-talk cancels on other keys.** If another key is pressed while ctrl + alt is held (for example ctrl + alt + T), that is someone else's shortcut. The session is cancelled and nothing is sent. Likewise a ctrl tap only counts towards the triple tap when nothing else is pressed with it.

**AssemblyAI's formatted previews are not turn ends.** `u3-rt-pro` sends formatted text for turns still in progress; only `end_of_turn` ends a turn, and after the final request an end of turn is only taken as final if its last word reaches within 1.5 s of the audio sent (replies lag when the connection opened late).

**Spooky's overlays stay above the taskbar.** All always-on-top windows share one band ordered by which was raised last, and the taskbar re-raises itself. `ui/window_layering.py`'s TopLayerKeeper re-raises the visible overlays every 300 ms without activating them (canvases first, the buddy last).

**Transient cursor mode.** When "Show Spooky" is off, pressing the hotkey fades the buddy in for that one interaction (recording, response, speech, pointing). It fades out one second after everything finishes.

## Folder structure

```
spooky-windows/
├── spooky/                         Python package (run with: python -m spooky)
│   ├── __main__.py                 Entry point: logging, config, tray, first-launch panel
│   ├── core/                       App brain and plumbing
│   │   ├── companion_manager.py    Central state machine: push-to-talk, response pipeline, onboarding
│   │   ├── app_configuration.py    .env settings + persisted user preferences
│   │   ├── updates.py              Verify signed release metadata and stage the installer
│   │   ├── main_thread_invoker.py  Run code on the Qt main thread from any thread
│   │   ├── start_with_windows.py   The per-user Run value behind the panel's start with Windows option
│   │   ├── action_center.py        Whether what Claude asked for happens: cards, permission, starting jobs
│   │   ├── computer_use_session.py One "do this on my screen" task: the loop, takeover and limits
│   │   ├── background_agents.py    Long jobs using the web only; the result is saved as a file
│   │   ├── onboarding_tour.py      The hands-on first-run tour, step by step
│   │   ├── response_timing.py      When each stage of an answer happened, for the first-word log line
│   │   ├── walkthrough_controller.py  Step-by-step walkthroughs: target ring, click check, settle, next step
│   │   ├── analytics.py            Analytics events (PostHog optional)
│   │   ├── api_key.py              Verify and store the user's Anthropic key
│   │   ├── task_recovery.py        Encrypted local checkpoints
│   │   ├── windows_data_protection.py  Windows DPAPI operations
│   │   └── windows_permissions.py  Microphone privacy check + Settings deep links
│   ├── ai/                         Talking to Claude
│   │   ├── claude_vision_client.py Streaming vision requests via the Anthropic SDK
│   │   ├── model_router.py         Auto model choice: Sonnet for screen, how-to and detail, Haiku for quick questions
│   │   ├── dictation_cleanup.py    Takes out fillers and self-corrections without changing what was said
│   │   ├── companion_prompts.py    System prompts (voice companion, onboarding demo), keyterms
│   │   ├── app_teaching_notes.py   Notes on the apps and sites people ask about most, picked by what is in front
│   │   ├── lesson_model.py          Validated lesson solids and built-in examples
│   │   ├── drawing_script_parser.py  <draw> tags: shapes + where in the speech each belongs
│   │   ├── speech_segmenter.py     Cuts the streaming reply into speakable pieces
│   │   ├── point_tag_parser.py     [POINT:...] parsing + screenshot-to-screen mapping
│   │   ├── teaching_intent.py      Contextual request analysis for guidance, lessons and plain answers
│   │   ├── diagram_reference.py    Optional public-domain reference thumbnails for a named topic
│   │   ├── walkthrough_ledger.py   Walkthrough task ledger + the hidden <step> record Claude keeps it current with
│   │   ├── reply_actions.py        Hidden action requests and editable <suggest> questions
│   │   ├── spoken_commands.py      Whole-command normalization for approvals and walkthroughs
│   │   ├── user_memory.py          What Spooky remembers between days: plain files on the PC, hidden <remember> tags
│   │   └── pointing_refiner.py     Puts the pointer exactly on the control (UI Automation snap, zoomed second look)
│   ├── voice/                      Hearing and speaking
│   │   ├── push_to_talk_shortcut_monitor.py  Global ctrl + alt hook + triple-tap ctrl for hands-free
│   │   ├── microphone_capture.py   16 kHz PCM16 mic stream (echo-cancelled) + audio level
│   │   ├── raw_microphone_conditioner.py  Raw mic audio to clean 16 kHz chunks: channel mix, rumble filter, limiter
│   │   ├── echo_canceller.py       WebRTC AEC3: takes Spooky's own voice out of the mic
│   │   ├── playback_reference.py   What the speakers played, when and how loud, for the echo canceller
│   │   ├── speaker_output.py       Plays Spooky's voice; ducks it while the user talks over it
│   │   ├── speech_turn_detector.py When the user starts and stops talking (pure numpy)
│   │   ├── hands_free_listener.py  Always-on listening: waiting, checking for "hey spooky", turn hand-over
│   │   ├── wake_word_spotter.py    Vosk phrase grammar and multilingual confirmation
│   │   ├── wake_word_model.py      Finds, downloads (SHA-256 checked) and unpacks the offline model
│   │   ├── listening_chime.py      The short tone played when "hey spooky" is heard
│   │   ├── speaker_state.py        Whether the speakers are muted, so the answer can show instead
│   │   ├── spoken_acknowledgements.py  Cached "okay, one sec" clips for slow answers
│   │   ├── local_speech.py         SAPI voice selection and caption fallback
│   │   ├── elevenlabs_tts_client.py  Shared streaming speech queue and optional cloud output
│   │   ├── system_speech_fallback.py  Windows SAPI voice for error messages
│   │   └── transcription/          Pluggable speech-to-text
│   │       ├── transcription_provider.py       Interface and provider choice
│   │       ├── local_whisper_provider.py       Explicit model install and local CPU transcription
│   │       ├── assemblyai_streaming_provider.py
│   │       ├── openai_upload_provider.py
│   │       └── windows_speech_provider.py
│   ├── screen/
│   │   ├── screen_capture.py       Multi-monitor JPEG screenshots (+ full-resolution copy for zoomed crops)
│   │   ├── ui_automation_lookup.py Real control under a point (name, type, exact edges) via UI Automation
│   │   ├── click_watcher.py        The user's clicks and Enter during a walkthrough (pynput hooks)
│   │   └── screen_change_watcher.py  Scroll / window move / page change while an answer is shown
│   ├── ui/                         Everything you see
│   │   ├── buddy_overlay_window.py The blue buddy: follow, waveform, spinner, stationary pointing, bubbles
│   │   ├── drawing_board.py        Canvases per monitor: timed annotations, worked examples and persistent step markers
│   │   ├── lesson_studio.py         Interactive whiteboard, annotation and visual replay
│   │   ├── model_view.py            Picking, rotation and background frame requests
│   │   ├── solid_render.py          CPU projection, lighting and depth tests
│   │   ├── lesson_board.py         Pen strokes, handwritten lines, sketches and image credits
│   │   ├── drawing_planner.py      Maps and times each mark (strokes, rings, boxes, regions, highlights, labels)
│   │   ├── pointer_trail.py        Circle and ask: the cursor's paint trail while the user talks, on the board and in the screenshot
│   │   ├── voice_status_pill.py    Guidance and hands-free status at the top of the screen (Always on, Listening, ...)
│   │   ├── captions_window.py      Captions at the bottom of the screen, following the voice word by word
│   │   ├── question_composer.py    Typed questions and the dismissible follow-up bar
│   │   ├── window_layering.py      Above-the-taskbar keeper + exclude-from-capture
│   │   ├── hand_drawn_strokes.py   Wobbly strokes, loops, boxes, arrowheads (pure geometry)
│   │   ├── companion_panel_window.py  Tray panel (API key, speech model, permissions, settings, onboarding)
│   │   ├── onboarding_media.py     Onboarding music
│   │   ├── action_card.py          Cards near the tray: permission, background jobs
│   │   ├── tour_card.py            The first-run tour's card: step, Next, Skip
│   │   ├── tray_icon.py            System tray icon and menu
│   │   ├── update_controller.py    Check in the background and restart only while idle
│   │   └── design_system.py        Colors and sizes
│   └── actions/
│       ├── text_insertion.py       Puts text into the app in front: types into confirmed fields, pastes otherwise
│       ├── quick_actions.py        Open a link, app or Settings page; media and volume
│       └── computer_driver.py      Carries out Claude's computer-use actions on the real screen
├── .github/                        Issue forms, review ownership, dependency updates and workflows
├── CONTRIBUTING.md                 Setup, tests and pull request process
├── CODE_OF_CONDUCT.md              Community expectations and moderation
├── SECURITY.md                     Private vulnerability reporting
├── SUPPORT.md                      Setup and troubleshooting
├── CHANGELOG.md                    Public Windows release notes
├── website/                        Spooky landing page with the Download for Windows button (static, see its README)
├── scripts/                        The installer build
│   ├── build_installer.ps1         One script: build venv, PyInstaller, key check, licences, Inno Setup
│   ├── sign_update.ps1             Sign the installer digest locally and optionally publish
│   ├── spooky.spec                 PyInstaller one-folder build (build\dist\Spooky\Spooky.exe)
│   ├── spooky_installer.iss        Inno Setup: per-user SpookySetup.exe, Start menu, start at sign-in
│   ├── build_steps.py              Bake settings, comtypes wrappers, icon, key check, licence notices
│   └── licenses/                   MIT, GPL and LGPL texts included with the installer
├── tests/                          pytest
├── docs/                           Architecture, capabilities, release guide, roadmap and licenses
├── models/                         (not committed) an installer can bundle the offline "hey spooky" model here
├── .env.example                    Every setting, documented
├── release.env.example             Optional public links used in installer builds
└── run_spooky.bat                  Double-click launcher
```

## Build & run

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# Optional developer settings are documented in .env.example
.\.venv\Scripts\python.exe -m spooky
.\.venv\Scripts\python.exe -m pytest
```

Logs, preferences, memory, task checkpoints, the encrypted key and optional speech models live under `%LOCALAPPDATA%\SpookyWindows`. The tray menu opens the log folder.

The installed copy checks signed releases on startup and every four hours. The public source repository accepts contributions. Keep release authority with the maintainer. Publish only the installer and signed update manifest as release assets in `tiwarishivam-pixel/spooky-releases`. The static site deploys separately. Never commit or distribute the local update signing key. Increase both version strings together. See the release guide for the one-time migration and publishing steps.

Build `dist\SpookySetup.exe` with Inno Setup 6 and Python 3.12. See [the release guide](docs/RELEASING.md).

```powershell
.\scripts\build_installer.ps1 -FreshVenv
```

## Code style & conventions

- **Clarity over brevity in names.** Someone with zero context should know what a variable or function does from its name alone. Use `original_question_last_answered_date`, not `orig_answered`. No single-letter names.
- Keep argument names identical to the variable passed in. Don't shorten `current_card_data` to `card`.
- Clear is better than clever. More lines are fine if they read better.
- Comments explain **why**, especially around Qt, Win32 and threading.
- All Qt/UI work happens on the main thread. Background threads use `MainThreadInvoker`.
- All buttons show a pointer cursor on hover.
- Do not add features or refactors beyond what was asked.

## Self-update instructions

When you change something this file describes (new or removed files, architecture, build steps, conventions), update this file and the folder tree above. Don't update it for small edits or bug fixes.
