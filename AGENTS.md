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
- **Text to speech**: ElevenLabs `eleven_flash_v2_5` through its `with-timestamps` endpoint, requested as raw PCM (`pcm_22050`) and played with sounddevice, so no MP3 decoder is needed. The per-character timings are what drawings are synced to. Replies are spoken while Claude is still writing them: `ai/speech_segmenter.py` hands out each finished sentence group (never cutting inside a `<draw>` tag), and `StreamingSpeech` fetches the next piece while the current one plays, so the first word comes after a few seconds however long the explanation is. Each piece's drawings start with its audio; a piece with only drawings waits its turn as a silent piece
- **Screen capture**: `QScreen.grabWindow` per monitor, downscaled to 1280 px on the long edge and saved as JPEG
- **Hiding Spooky from its own screenshots**: `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` on the overlay and video windows
- **Voice input**: sounddevice `RawInputStream` (16 kHz mono PCM16, 50 ms chunks). The shortcut comes from a pynput low-level keyboard hook. Every chunk first goes through `voice/echo_canceller.py` (WebRTC AEC3 via the `livekit` package, run locally), fed with what the speakers are playing from `voice/playback_reference.py`, so Spooky never hears itself
- **Hands-free mode (HeyClicky's always-on mode)**: ctrl tapped three times, or the tray menu / panel, toggles it; it is off at every launch. The mic stays open and `voice/speech_turn_detector.py` (energy above the room's background, voice band, pure numpy) spots when the user starts and stops talking; `voice/hands_free_listener.py` keeps 1.5 s of pre-roll and hands each turn to a fresh transcription session. Nothing leaves the PC until speech is detected. A turn ends after 0.7 s of silence (AssemblyAI's own end-of-turn cut questions at "hey spooky, ..."); a hands-free question Spooky hasn't started answering is joined to what the user says next. Talking over Spooky interrupts it (barge-in): while Spooky is audible a chunk counts as the user only if it lost less than 8 dB to echo cancelling, and only once the canceller has heard 8 s of Spooky (before that it both leaks echo and mutes the user, so Spooky doesn't listen while it talks). `ui/voice_status_pill.py` shows Always on / Listening / Thinking / Speaking at the top centre of the screen
- **Faster first response**: if the answer hasn't started 0.9 s after the question, `voice/spoken_acknowledgements.py` plays a short "okay, one sec" (synthesized once in Spooky's voice, cached under `%LOCALAPPDATA%\SpookyWindows\acknowledgements`); `SPOOKY_ACKNOWLEDGEMENTS=off` turns it off. The Claude and ElevenLabs connections are warmed while the user is still talking, and the next AssemblyAI token is fetched ahead of time (it takes 1.5 to 2 s)
- **Element pointing**: `ai/point_tag_parser.py` parses the tag and maps screenshot pixels to Qt global logical coordinates. `ai/pointing_refiner.py` then sharpens that guess while the reply is spoken: it snaps to the real control found by Windows UI Automation (`screen/ui_automation_lookup.py`) when its name matches the label, or to the nearby control with that name when the guess landed on a neighbour, otherwise asks Claude again on a zoomed-in full-resolution crop. The buddy flies a quadratic bezier arc there and lands with its tip on the spot
- **Explaining visually (HeyClicky style)**: Claude puts `<draw>{...}</draw>` tags right before the words they illustrate, about one mark per sentence. Everything is drawn straight on the user's own content in one ink, the buddy's blue: thin lines, curves, arrows, snug rings, clean rounded boxes, dashed tinted regions, highlighter swipes that fade after 2 s, and small filled pill labels of one to three words. There is no board or window of Spooky's own; a diagram of something not on screen is drawn in empty space inside the app. `ai/drawing_script_parser.py` strips the tags and records where each sat; `ui/drawing_planner.py` maps and times them, one mark after another; `ui/drawing_board.py` paints them on one click-through canvas per monitor (excluded from screenshots) as each word is spoken, and reports the pen position so the buddy rides each stroke. Marks stay while Spooky is talking and fade 0.6 s after it stops; the next push-to-talk wipes them
- **Keeping answers matched to the screen**: `screen/screen_change_watcher.py` watches the window in front from the moment of the screenshot, on a background thread. Scrolling (measured by phase correlation of small GDI snapshots) or dragging the window moves the drawings and pointer with the content; switching window or page stops an answer that draws or points, wipes its marks and says the screen changed
- **Analytics**: same event names as the original. Events go to your own PostHog project if `POSTHOG_API_KEY` is set, otherwise only to the log

### API access: direct mode or worker proxy

| Mode | When | How |
|------|------|-----|
| Direct | Your own PC, development | Keys in `.env`. The app calls Anthropic, AssemblyAI and ElevenLabs itself |
| Proxy | Shipping to other people | `SPOOKY_WORKER_URL` set. Every call goes through `worker/` (Cloudflare), which holds the keys |

| Worker route | Upstream | Purpose |
|-------|----------|---------|
| `POST /auth/start` | Resend (email) | `{email}`: emails a 6-digit sign-in code (10 min, 5 tries) |
| `POST /auth/verify` | | `{email, code}` → `{session_token, account}`; creates the account on first sign-in |
| `GET /account` | | Plan, questions used and left this month, whether upgrading is set up |
| `POST /v1/messages` (and `/chat`) | `api.anthropic.com/v1/messages` | Claude vision + streaming (the SDK calls `/v1/messages`). A question uses one credit |
| `POST /tts` | `api.elevenlabs.io/v1/text-to-speech/{voiceId}` | ElevenLabs audio; query string forwarded |
| `POST /tts-with-timestamps` | `api.elevenlabs.io/v1/text-to-speech/{voiceId}/with-timestamps` | Audio plus per-character timings (what the app uses) |
| `POST /transcribe-token` | `streaming.assemblyai.com/v3/token` | Short-lived (480 s) AssemblyAI token |
| `POST /billing/checkout` | Stripe Checkout | `{url}` of a subscription Checkout for Pro |
| `POST /billing/portal` | Stripe Customer Portal | `{url}` where a Pro user cancels or changes their card |
| `POST /stripe/webhook` | from Stripe | Signed subscription events; sets the user's plan from the subscription's current status |
| `GET /checkout/success`, `/checkout/cancelled`, `/billing/return` | | Short pages Stripe sends the browser back to |

Every app route except signing in needs `Authorization: Bearer <session token>`; the webhook and the pages don't take the app secret.

**Accounts and credits** (`worker/src/accounts.ts`, D1 database `spooky-accounts`, schema in `worker/migrations/`). Free plan: 30 questions a calendar month (UTC); Pro: unlimited, $20 a month, with a fair-use limit of 40 questions per 5 minutes and 600 a day. The app labels each Claude request with `x-spooky-request-kind`: `question` (the voice pipeline, one credit), `pointing-check` or `onboarding-demo` (no credit, but they must be one message with at most one image, and on the free plan only 3 per question asked plus 3). A question Claude fails to answer is given back. Out of questions is a 402 with error type `spooky_out_of_questions`; the app then says so in Spooky's voice (speech needs a session, not credits). Session tokens are HMAC-signed (`SESSION_SIGNING_SECRET`), last 180 days, and are stored by the app in `account.json`, DPAPI-encrypted and tied to the worker URL they came from (`spooky/core/spooky_account.py`).

**Stripe** (`worker/src/stripe-billing.ts`): REST calls with `fetch`, API version pinned. Each user gets a Stripe Customer before their first Checkout, so every subscription event maps back to a user through its customer. The webhook verifies the signature, then re-fetches the subscription and sets `pro` when it is active, trialing or past_due on the Pro price; an event about an older subscription can't undo a newer one.

Worker secrets: `ANTHROPIC_API_KEY`, `ASSEMBLYAI_API_KEY`, `ELEVENLABS_API_KEY`, `SESSION_SIGNING_SECRET`, `RESEND_API_KEY`, `STRIPE_SECRET_KEY` (a restricted `rk_` key), `STRIPE_WEBHOOK_SECRET`, optional `SPOOKY_APP_SECRET`. Worker vars: `ELEVENLABS_VOICE_ID`, `STRIPE_PRO_PRICE_ID`, `SIGN_IN_EMAIL_FROM`; for local runs only, `SIGN_IN_CODE_DELIVERY=log` prints codes to the wrangler console. Binding: `DB` (D1).

### Key architecture decisions

**One small moving overlay window, not one full-screen window per monitor.** The buddy is a 380x110 click-through, always-on-top, frameless window that moves with the buddy every frame. Repainting it is far cheaper than repainting whole transparent screens, and it crosses monitors on its own.

**Every coordinate is in Qt global logical pixels.** `QCursor.pos()`, `QScreen.geometry()` and the overlay position all use Qt's DPI-independent space. Screenshot pixels are scaled with the matching `QScreen.geometry()`, so mixed-DPI multi-monitor setups map correctly. Windows has a top-left origin, so unlike macOS there is no Y flip.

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
│   │   ├── main_thread_invoker.py  Run code on the Qt main thread from any thread
│   │   ├── analytics.py            Analytics events (PostHog optional)
│   │   ├── spooky_account.py       Proxy mode: sign-in by emailed code, session token, plan + questions left
│   │   ├── windows_data_protection.py  DPAPI encryption for the saved session token
│   │   └── windows_permissions.py  Microphone privacy check + Settings deep links
│   ├── ai/                         Talking to Claude
│   │   ├── claude_vision_client.py Streaming vision requests via the Anthropic SDK
│   │   ├── companion_prompts.py    System prompts (voice companion, onboarding demo), keyterms
│   │   ├── drawing_script_parser.py  <draw> tags: shapes + where in the speech each belongs
│   │   ├── speech_segmenter.py     Cuts the streaming reply into speakable pieces
│   │   ├── point_tag_parser.py     [POINT:...] parsing + screenshot-to-screen mapping
│   │   └── pointing_refiner.py     Puts the pointer exactly on the control (UI Automation snap, zoomed second look)
│   ├── voice/                      Hearing and speaking
│   │   ├── push_to_talk_shortcut_monitor.py  Global ctrl + alt hook + triple-tap ctrl for hands-free
│   │   ├── microphone_capture.py   16 kHz PCM16 mic stream (echo-cancelled) + audio level
│   │   ├── echo_canceller.py       WebRTC AEC3: takes Spooky's own voice out of the mic
│   │   ├── playback_reference.py   What the speakers played and when, for the echo canceller
│   │   ├── speech_turn_detector.py When the user starts and stops talking (pure numpy)
│   │   ├── hands_free_listener.py  Always-on listening: pre-roll, turns, hand-over to transcription
│   │   ├── spoken_acknowledgements.py  Cached "okay, one sec" clips for slow answers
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
│   │   ├── drawing_board.py        Canvases per monitor: paints the marks in one ink, pen position, clears when speech stops
│   │   ├── drawing_planner.py      Maps and times each mark (strokes, rings, boxes, regions, highlights, labels)
│   │   ├── voice_status_pill.py    Hands-free status at the top of the screen (Always on, Listening, ...)
│   │   ├── window_layering.py      Above-the-taskbar keeper + exclude-from-capture
│   │   ├── hand_drawn_strokes.py   Wobbly strokes, loops, boxes, arrowheads (pure geometry)
│   │   ├── companion_panel_window.py  Tray panel (status, account, permissions, settings, onboarding)
│   │   ├── onboarding_media.py     Intro video window + onboarding music
│   │   ├── tray_icon.py            System tray icon and menu
│   │   └── design_system.py        Colors and sizes
│   └── actions/                    (next phase) letting Spooky click and type for you
├── worker/                         Cloudflare Worker proxy (TypeScript)
│   ├── src/index.ts                Routes, app secret, sessions
│   ├── src/accounts.ts             Sign-in codes, users, monthly question credits
│   ├── src/claude-requests.ts      What /v1/messages accepts (models, sizes, request kinds)
│   ├── src/stripe-billing.ts       Checkout, Customer Portal, signed webhook
│   ├── src/rate-limits.ts          Fixed-window limits in D1
│   ├── src/session-tokens.ts       HMAC-signed session tokens
│   ├── src/sign-in-email.ts        Resend, or the console for local runs
│   ├── src/upstream-proxies.ts     Forwarding to Claude, ElevenLabs, AssemblyAI
│   ├── migrations/                 D1 schema
│   └── test/                       node:test suite on Node's built-in SQLite (npm test)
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

Logs, preferences and the signed-in session live in `%LOCALAPPDATA%\SpookyWindows\` (`spooky.log`, `preferences.json`, `account.json`). The tray menu has "Open log folder".

Cloudflare Worker, locally (Node 22.13 or newer for the tests). Copy `worker/.dev.vars.example` to `worker/.dev.vars` and fill it in, then point the app at it with `SPOOKY_WORKER_URL=http://127.0.0.1:8787`. Sign-in codes appear in the wrangler console:

```bash
cd worker
npm install
npm test
npx wrangler d1 migrations apply spooky-accounts --local
npx wrangler dev
stripe listen --forward-to http://127.0.0.1:8787/stripe/webhook
```

Deployed (a paid Workers plan is recommended: requests carry screenshots, more than the free plan's CPU allowance likes):

```bash
cd worker
npx wrangler d1 create spooky-accounts        # paste the database_id into wrangler.toml
npx wrangler d1 migrations apply spooky-accounts --remote
npx wrangler secret put ANTHROPIC_API_KEY
npx wrangler secret put ASSEMBLYAI_API_KEY
npx wrangler secret put ELEVENLABS_API_KEY
npx wrangler secret put SESSION_SIGNING_SECRET
npx wrangler secret put RESEND_API_KEY
npx wrangler secret put STRIPE_SECRET_KEY
npx wrangler secret put STRIPE_WEBHOOK_SECRET
npx wrangler deploy
```

Then set `STRIPE_PRO_PRICE_ID` and `SIGN_IN_EMAIL_FROM` in `wrangler.toml`, add a Stripe webhook endpoint at `<worker>/stripe/webhook` for `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `customer.subscription.created/updated/deleted/paused/resumed`, `invoice.paid` and `invoice.payment_failed`, and save the Customer Portal settings once in the Stripe Dashboard.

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
