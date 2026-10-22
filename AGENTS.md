# Spooky for Windows - Agent Instructions

<!-- Single source of truth for AI coding agents. CLAUDE.md points here. -->

## Overview

Windows system-tray companion app, ported to Python from the macOS Swift app [farzaa/clicky](https://github.com/farzaa/clicky) (MIT). It lives in the system tray (no taskbar button, no main window). Left-clicking the tray icon opens a floating panel with the companion controls. Holding the push-to-talk shortcut (ctrl + alt) records your voice and transcribes it live with AssemblyAI. The transcript and a screenshot of every monitor go to Claude. Claude's reply streams back, is spoken with ElevenLabs, and can carry a `[POINT:x,y:label:screenN]` tag that makes the blue buddy fly over and point at a UI element.

To compare with the original, clone it anywhere outside this repo (`git clone https://github.com/farzaa/clicky.git`). `docs/PORTING_NOTES.md` maps every Swift file to its Python counterpart and records each Windows-specific decision.

## Architecture

- **App type**: tray-only Qt app (`QApplication.setQuitOnLastWindowClosed(False)`)
- **Language / UI**: Python 3.12 + PySide6 (Qt 6). QtMultimedia for the onboarding video and music
- **Pattern**: one `CompanionManager` (QObject) state machine on the Qt main thread. Background threads (keyboard hook, audio callback, websocket, Claude request) hand work back through `MainThreadInvoker`
- **AI chat**: Claude Sonnet 5.5 by default, Haiku 5.5 as the cheaper option, through the official `anthropic` SDK with streaming, `effort: low`, and the server-side refusal fallback on Sonnet
- **Speech to text**: AssemblyAI v3 real-time websocket (`u3-rt-pro`). Fallbacks are OpenAI upload (`gpt-4o-transcribe`) and the built-in Windows recogniser (WinRT)
- **Text to speech**: ElevenLabs `eleven_flash_v2_5` through its `with-timestamps` endpoint, requested as raw PCM (`pcm_22050`) and played with sounddevice, so no MP3 decoder is needed. The per-character timings are what drawings are synced to. Replies are spoken while Claude is still writing them: `ai/speech_segmenter.py` hands out each finished sentence group (never cutting inside a `<draw>` tag), and `StreamingSpeech` fetches the next piece while the current one plays, so the first word comes after a few seconds however long the explanation is. Each piece's visuals and captions start with its audio; a piece with only visuals waits its turn as a silent piece
- **Screen capture**: `QScreen.grabWindow` per monitor, downscaled to 1280 px on the long edge and saved as JPEG
- **Hiding Spooky from its own screenshots**: `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` on the overlay and video windows
- **Voice input**: sounddevice `RawInputStream` (16 kHz mono PCM16, 50 ms chunks). The shortcut comes from a pynput low-level keyboard hook
- **Element pointing**: `ai/point_tag_parser.py` parses the tag and maps screenshot pixels to Qt global logical coordinates. `ai/pointing_refiner.py` then sharpens that guess while the reply is spoken: it snaps to the real control found by Windows UI Automation (`screen/ui_automation_lookup.py`) when its name matches the label, or to the nearby control with that name when the guess landed on a neighbour, otherwise asks Claude again on a zoomed-in full-resolution crop. The buddy flies a quadratic bezier arc there and lands with its tip on the spot
- **Explaining visually**: Claude puts `<draw>{...}</draw>` tags right before the words they illustrate. On the user's content: lines, curves, arrows, loops, boxes, highlights, a spotlight, a zoom lens, step badges, callouts, handwritten notes and typeset maths. For things not on screen: a frosted glass board (its own 1000 x 625 grid) holding maths derivations, graphs and diagrams, placed by `ui/board_placement.py` in the emptiest spot beside the subject, with `link` arrows back to the page. `ai/drawing_script_parser.py` strips the tags and records where each sat; `ui/drawing_planner.py` maps and times them (maths via matplotlib mathtext in `ui/math_rendering.py`, graph formulas via the no-eval `ai/safe_math_expression.py`); `ui/drawing_board.py` paints them on one click-through canvas per monitor (excluded from screenshots) as each word is spoken, with live captions, and reports the pen position so the buddy rides each stroke. Marks stay 15 s after the speech, then fade; the next push-to-talk wipes them
- **Keeping answers matched to the screen**: `screen/screen_change_watcher.py` watches the window in front from the moment of the screenshot, on a background thread. Scrolling (measured by phase correlation of small GDI snapshots) or dragging the window moves the drawings and pointer with the content; switching window or page stops an answer that draws or points, wipes its marks and says the screen changed
- **Analytics**: same event names as the original. Events go to your own PostHog project if `POSTHOG_API_KEY` is set, otherwise only to the log

### API access: direct mode or worker proxy

| Mode | When | How |
|------|------|-----|
| Direct | Your own PC, development | Keys in `.env`. The app calls Anthropic, AssemblyAI and ElevenLabs itself |
| Proxy | Shipping to other people | `SPOOKY_WORKER_URL` set. Every call goes through `worker/` (Cloudflare), which holds the keys |

| Worker route | Upstream | Purpose |
|-------|----------|---------|
| `POST /v1/messages` (and `/chat`) | `api.anthropic.com/v1/messages` | Claude vision + streaming (the SDK calls `/v1/messages`) |
| `POST /tts` | `api.elevenlabs.io/v1/text-to-speech/{voiceId}` | ElevenLabs audio; query string forwarded |
| `POST /tts-with-timestamps` | `api.elevenlabs.io/v1/text-to-speech/{voiceId}/with-timestamps` | Audio plus per-character timings (what the app uses) |
| `POST /transcribe-token` | `streaming.assemblyai.com/v3/token` | Short-lived (480 s) AssemblyAI token |

Worker secrets: `ANTHROPIC_API_KEY`, `ASSEMBLYAI_API_KEY`, `ELEVENLABS_API_KEY`, optional `SPOOKY_APP_SECRET`. Worker var: `ELEVENLABS_VOICE_ID`.

### Key architecture decisions

**One small moving overlay window, not one full-screen window per monitor.** The buddy is a 380x110 click-through, always-on-top, frameless window that moves with the buddy every frame. Repainting it is far cheaper than repainting whole transparent screens, and it crosses monitors on its own.

**Every coordinate is in Qt global logical pixels.** `QCursor.pos()`, `QScreen.geometry()` and the overlay position all use Qt's DPI-independent space. Screenshot pixels are scaled with the matching `QScreen.geometry()`, so mixed-DPI multi-monitor setups map correctly. Windows has a top-left origin, so unlike macOS there is no Y flip.

**Screenshots run on the main thread.** `QScreen.grabWindow` is GUI-thread only, so the response thread calls it through `MainThreadInvoker.run_and_wait`.

**Audio is buffered until the websocket is ready.** Mic chunks and control messages share one queue, so words spoken while the connection is opening are not lost, and `ForceEndpoint` is always sent after the last audio chunk.

**Push-to-talk cancels on other keys.** If another key is pressed while ctrl + alt is held (for example ctrl + alt + T), that is someone else's shortcut. The session is cancelled and nothing is sent.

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
│   │   ├── main_thread_invoker.py  Run code on the Qt main thread from any thread
│   │   ├── analytics.py            Analytics events (PostHog optional)
│   │   └── windows_permissions.py  Microphone privacy check + Settings deep links
│   ├── ai/                         Talking to Claude
│   │   ├── claude_vision_client.py Streaming vision requests via the Anthropic SDK
│   │   ├── companion_prompts.py    System prompts (voice companion, onboarding demo), keyterms
│   │   ├── drawing_script_parser.py  <draw> tags: shapes + where in the speech each belongs
│   │   ├── speech_segmenter.py     Cuts the streaming reply into speakable pieces
│   │   ├── safe_math_expression.py   Graph formulas like "x^2 - 4*x" as functions, never eval'd
│   │   ├── point_tag_parser.py     [POINT:...] parsing + screenshot-to-screen mapping
│   │   └── pointing_refiner.py     Puts the pointer exactly on the control (UI Automation snap, zoomed second look)
│   ├── voice/                      Hearing and speaking
│   │   ├── push_to_talk_shortcut_monitor.py  Global ctrl + alt hook
│   │   ├── microphone_capture.py   16 kHz PCM16 mic stream + audio level
│   │   ├── elevenlabs_tts_client.py  Speech with timings; StreamingSpeech plays a reply piece by piece
│   │   ├── system_speech_fallback.py  Windows SAPI voice for error messages
│   │   └── transcription/          Pluggable speech-to-text
│   │       ├── transcription_provider.py       Interface + provider factory with fallbacks
│   │       ├── assemblyai_streaming_provider.py
│   │       ├── openai_upload_provider.py
│   │       └── windows_speech_provider.py
│   ├── screen/
│   │   ├── screen_capture.py       Multi-monitor JPEG screenshots (+ full-resolution copy for zoomed crops)
│   │   ├── ui_automation_lookup.py Real control under a point (name, type, exact edges) via UI Automation
│   │   └── screen_change_watcher.py  Scroll / window move / page change while an answer is shown
│   ├── ui/                         Everything you see
│   │   ├── buddy_overlay_window.py The blue buddy: follow, waveform, spinner, flight, bubbles
│   │   ├── drawing_board.py        Canvases per monitor: paints the visuals, captions, pen position
│   │   ├── drawing_planner.py      Maps and times each visual (board, maths, graphs, callouts, zoom)
│   │   ├── board_placement.py      Picks the emptiest spot for the glass board (pure numpy)
│   │   ├── math_rendering.py       Typeset maths images via matplotlib mathtext
│   │   ├── window_layering.py      Above-the-taskbar keeper + exclude-from-capture
│   │   ├── hand_drawn_strokes.py   Wobbly strokes, loops, boxes, arrowheads (pure geometry)
│   │   ├── companion_panel_window.py  Tray panel (status, permissions, settings, onboarding)
│   │   ├── onboarding_media.py     Intro video window + onboarding music
│   │   ├── tray_icon.py            System tray icon and menu
│   │   └── design_system.py        Colors and sizes
│   └── actions/                    (next phase) letting Spooky click and type for you
├── worker/                         Cloudflare Worker proxy (TypeScript)
├── tests/                          pytest
├── docs/                           PORTING_NOTES.md (Swift→Python map), ROADMAP.md
├── .env.example                    Every setting, documented
└── run_spooky.bat                  Double-click launcher
```

## Build & run

```bash
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env      # then fill in your keys
.venv\Scripts\python -m spooky
.venv\Scripts\python -m pytest
```

Logs and preferences live in `%LOCALAPPDATA%\SpookyWindows\` (`spooky.log`, `preferences.json`). The tray menu has "Open log folder".

Cloudflare Worker:

```bash
cd worker
npm install
npx wrangler secret put ANTHROPIC_API_KEY
npx wrangler secret put ASSEMBLYAI_API_KEY
npx wrangler secret put ELEVENLABS_API_KEY
npx wrangler deploy
```

## Code style & conventions

Carried over from the original project:

- **Clarity over brevity in names.** Someone with zero context should know what a variable or function does from its name alone. Use `original_question_last_answered_date`, not `orig_answered`. No single-letter names.
- Keep argument names identical to the variable passed in. Don't shorten `current_card_data` to `card`.
- Clear is better than clever. More lines are fine if they read better.
- Comments explain **why**, especially around Qt, Win32 and threading.
- All Qt/UI work happens on the main thread. Background threads use `MainThreadInvoker`.
- All buttons show a pointer cursor on hover.
- Do not add features or refactors beyond what was asked.

## Self-update instructions

When you change something this file describes (new or removed files, architecture, build steps, conventions), update this file and the folder tree above. Don't update it for small edits or bug fixes.
