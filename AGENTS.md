# Spooky for Windows - Agent Instructions

<!-- Single source of truth for AI coding agents. CLAUDE.md points here. -->

## Overview

Windows system-tray companion app, ported to Python from the macOS Swift app [farzaa/clicky](https://github.com/farzaa/clicky) (MIT). It lives in the system tray (no taskbar button, no main window). Left-clicking the tray icon opens a floating panel with the companion controls. Holding the push-to-talk shortcut (ctrl + alt) records your voice and transcribes it live with AssemblyAI. The transcript and a screenshot of every monitor go to Claude. Claude's reply streams back, is spoken with ElevenLabs, and can carry a `[POINT:x,y:label:screenN]` tag that makes the blue buddy fly over and point at a UI element.

To compare with the original, clone it anywhere outside this repo (`git clone https://github.com/farzaa/clicky.git`). `docs/PORTING_NOTES.md` maps every Swift file to its Python counterpart and records each Windows-specific decision.

## Architecture

- **App type**: tray-only Qt app (`QApplication.setQuitOnLastWindowClosed(False)`)
- **Language / UI**: Python 3.12 + PySide6 (Qt 6). QtMultimedia for the onboarding video and music
- **Pattern**: one `CompanionManager` (QObject) state machine on the Qt main thread. Background threads (keyboard hook, audio callback, websocket, Claude request) hand work back through `MainThreadInvoker`
- **AI chat**: Claude Sonnet 5.5 and Haiku 5.5 through the official `anthropic` SDK with streaming, `effort: low`, the server-side refusal fallback on Sonnet, and the system prompt cached (`cache_control`, read at a tenth of the price for 5 minutes). Free accounts can choose Haiku only; Pro can choose Auto, Haiku or Sonnet. `ai/model_router.py` sends short Auto questions with no sign of the screen to Haiku, and everything else (screen questions, how-tos, explanations, questions over 12 words, short follow-ups within 90 s of a deeper answer) to Sonnet, with asks for detail at `medium` effort; plain word rules, so routing costs no time. Tasks and pointing checks always use Sonnet regardless of the normal-question picker. Measured on the real prompt with a screenshot, Haiku was not faster to its first word than Sonnet (both 1 to 2.5 s), so routing is about cost (a Haiku answer costs about a twentieth). Every question carries the user's local date, time and time zone, and the previous question keeps its screenshots for 10 minutes (labelled "earlier screen") so "the page I just left" works. Every answer logs one line, `First word 2.30 s after the question (transcript, screenshot, Claude to first text, voice)` (`core/response_timing.py`)
- **Speech to text**: AssemblyAI v3 real-time websocket (`u3-rt-pro`). Fallbacks are OpenAI upload (`gpt-4o-transcribe`) and the built-in Windows recogniser (WinRT)
- **Text to speech**: ElevenLabs `eleven_flash_v2_5` through its `with-timestamps` endpoint, requested as raw PCM (`pcm_22050`) and played through a sounddevice output stream (`voice/speaker_output.py`, which can turn Spooky down while the user talks over it), so no MP3 decoder is needed. The per-character timings are what drawings are synced to. Replies are spoken while Claude is still writing them: `ai/speech_segmenter.py` hands out each finished sentence group (never cutting inside a `<draw>` tag), and `StreamingSpeech` fetches the next piece while the current one plays, so the first word comes after a few seconds however long the explanation is. Each piece's drawings start with its audio; a piece with only drawings waits its turn as a silent piece
- **Screen capture**: `QScreen.grabWindow` per monitor, downscaled to 1280 px on the long edge and saved as JPEG
- **Hiding Spooky from its own screenshots**: `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` on the overlay and video windows
- **Voice input**: 16 kHz mono PCM16 in 50 ms chunks. With no particular microphone chosen, sounddevice opens the Windows default in WASAPI raw mode: on an Intel Smart Sound laptop array, Windows' audio processing delivered silence to every normal route (MME, DirectSound, WASAPI) for hours at a time while its own level meter moved, and raw mode still carried the sound. `voice/raw_microphone_conditioner.py` then does what that processing did: mixes the channels (only one of that array's two has the microphone on it), removes rumble under 130 Hz (95% of the energy; a higher cutoff made the recognizer worse), limits samples that go past full scale, and resamples. If raw mode won't open, or a microphone was chosen in the panel, the normal route is used; `SPOOKY_RAW_MICROPHONE=off` forces that. `SPOOKY_LOG_WAKE_WORD_CHECKS=on` logs what the offline recognizer heard. The shortcut comes from a pynput low-level keyboard hook. Every chunk first goes through `voice/echo_canceller.py` (WebRTC AEC3 via the `livekit` package, run locally), fed with what the speakers are playing from `voice/playback_reference.py`, so Spooky never hears itself. A recording left open can go silent without failing (an Intel Smart Sound laptop mic did after sleep: chunks kept coming, all near zero), so `MicrophoneCapture` reports a gap in its audio and the manager reopens it then, when it sends nothing for 20 s, for every push-to-talk press, and every 60 s while hands-free waits (a reopen costs about 0.3 s of audio)
- **Hands-free mode (HeyClicky's always-on mode, plus a wake phrase)**: ctrl tapped three times, or the tray menu / panel, toggles it, and the choice is remembered between launches (off on a fresh install). Spooky only answers when it hears "hey spooky". The mic stays open; `voice/speech_turn_detector.py` (energy above the room's background, voice band, pure numpy) spots someone talking, and `voice/hands_free_listener.py` (on its own worker thread) then feeds that audio, with 1.5 s of pre-roll, to `voice/wake_word_spotter.py`, the first of two steps, as with Alexa: an offline Vosk recognizer restricted to just the phrase, with quiet microphones boosted to a normal speaking level first (its full vocabulary only knows American English, and never fired on a real Indian English voice). That restriction also fires on some near misses, so it only opens a fresh transcription session, which gets the last 2.5 s and the rest of the turn; step two is `transcript_confirms_wake_phrase`, and if the transcript doesn't hold the phrase nothing is answered. So talk that sounds like the phrase is sent for transcription; other talk never leaves the PC. Words before the phrase are dropped from the transcript, and only sound within 12 dB of how loud the phrase was keeps the turn going, so quieter background voices count as silence; turns end after 0.7 s of silence or 20 s. It works like Alexa: `voice/listening_chime.py` plays a short tone as soon as the phrase is heard, and the question can follow in one breath or after a pause. Until 0.4 s of the speaker's voice has followed the phrase, silence doesn't end the turn for up to 8 s, and a bare "hey spooky" with nothing after it goes back to waiting without calling Claude. The 41 MB model (`vosk-model-small-en-us-0.15`) is found in `models/` (bundled by an installer) or `%LOCALAPPDATA%\SpookyWindows\models`, else `voice/wake_word_model.py` downloads it once in the background at first launch (`SPOOKY_WAKE_WORD_MODEL_URL` to self-host), checks a pinned SHA-256 and unpacks it safely. Saying "hey spooky" over Spooky interrupts it (barge-in), through laptop speakers too, which HeyClicky limits to headphones. That needs echo cancellation (`SPOOKY_ECHO_CANCELLATION=on`; it is off by default, and then hands-free doesn't listen while Spooky talks, but ctrl + alt still interrupts). While Spooky plays loud, the echo canceller mutes much of the user's voice, so three things help: (1) ducking: the first chunk that sounds like someone talking over Spooky (it lost under 20 dB to echo cancelling) turns Spooky down to 20% until 1 s after the last such chunk, for at most 2.5 s, then not again for 2.5 s; `voice/speaker_output.py` plays every clip through its own output stream that scales it by the volume `voice/playback_reference.py` holds, and the echo canceller's reference is scaled the same way; (2) during talk-over the spotter hears the raw microphone, not the echo-cancelled audio, whose suppressor garbles the user ("he's a rookie"), while the transcriber still gets echo-cancelled audio; (3) the spotter starts 0.5 s before the user's voice was first noticed, not 1.5 s, so Spooky's own last words don't run into the phrase. At the very start of an utterance "a spooky", "he spooky" and "he a spooky" count as a clipped "hey spooky". In simulated rooms (3 rooms, quiet/medium/loud speakers, two speaking levels; recorded voices, the real canceller, listener and spotter, measured by a closed-loop script in which ducking also lowers the echo) talk-over through speakers was heard in 13 of 18 cases (2 of 18 before) and with headphones in 6 of 6, about 0.8 s after the first word; the misses were loud speakers and one room where the user's voice wasn't noticed until after the phrase. Speech without the phrase and Spooky's echo alone never triggered. In one room whose canceller let short bursts of echo slip, Spooky's echo alone made it dip for about 1 s at a time (23.5 s over 360 s of Spooky talking alone, none in the other rooms). Where it is missed, ctrl + alt interrupts reliably. Before the spotter gets any of it: while Spooky is audible a chunk counts as the user only if it lost less than 8 dB to echo cancelling, and only once the canceller has heard 8 s of Spooky (before that it both leaks echo and mutes the user, so Spooky doesn't listen while it talks). `ui/voice_status_pill.py` shows Say "hey spooky" / Listening / Thinking / Speaking ("Getting ready…" while the model loads) at the top centre of the screen
- **Faster first response**: if the answer hasn't started 0.9 s after the question, `voice/spoken_acknowledgements.py` plays a short "okay, one sec" (synthesized once in Spooky's voice, cached under `%LOCALAPPDATA%\SpookyWindows\acknowledgements`); `SPOOKY_ACKNOWLEDGEMENTS=off` turns it off. The Claude and ElevenLabs connections are warmed while the user is still talking, and the next AssemblyAI token is fetched ahead of time (it takes 1.5 to 2 s)
- **Element pointing**: `ai/point_tag_parser.py` parses the tag and maps screenshot pixels to Qt global logical coordinates. `ai/pointing_refiner.py` then sharpens that guess while the reply is spoken: it snaps to the real control found by Windows UI Automation (`screen/ui_automation_lookup.py`) when its name matches the label, or to the nearby control with that name when the guess landed on a neighbour, otherwise asks Claude again on a zoomed-in full-resolution crop. The buddy flies a quadratic bezier arc there and lands with its tip on the spot
- **Step-by-step walkthroughs (no step cap)**: when the user asks how to do a multi-click task, Claude's answer gives only the first step, points at it and ends with a hidden `<step>{...}</step>` record (goal, plan, instruction, target, kind, expect) that is never spoken (`ai/speech_segmenter.py` never cuts inside it). `core/walkthrough_controller.py` then rings the target on the drawing board (a ring that survives the speech ending), watches clicks with a pynput mouse hook (`screen/click_watcher.py`) and checks each against the control's exact UI Automation edges (`ai/pointing_refiner.py` now returns the control). On target, the step is logged, Spooky waits until the screen stops changing (`wait_for_screen_to_settle` in `screen/screen_change_watcher.py`) and asks Claude for the next step with only the task ledger (`ai/walkthrough_ledger.py`: goal, plan, done steps, failed attempts, current step) plus a fresh screenshot, not the conversation, so step 50 costs what step 5 does. A click elsewhere gets a "this one" nudge without an AI call; a page change, Enter after a typing step, or the user's words also move it on; "stop" ends it. The ledger is saved to `%LOCALAPPDATA%\SpookyWindows\walkthrough.json` after every change, so "continue" resumes after a restart
- **Circle and ask (HeyClicky's spatial context)**: while the user talks (push-to-talk or hands-free), `ui/pointer_trail.py` samples the cursor and paints a trail on the drawing board, once the cursor has travelled 40 px, so a hand resting on the mouse leaves nothing. Spooky's canvases are hidden from screenshots, so `screen/screen_capture.py` also paints the trail into the downscaled JPEG (not the full-resolution copy, which zoomed pointing checks read), and the image's label says where it is. A question with a trail always goes to Sonnet on Auto. The trail clears when the answer starts
- **Typed questions**: ctrl tapped twice (`push_to_talk_shortcut_monitor.py`, after a 0.3 s wait to see that no third tap is coming) or the tray menu opens `ui/question_composer.py`, a text box near the cursor. It takes the keyboard from the app in front (Windows refuses that to a background app, so `take_foreground` in `ui/window_layering.py` joins the foreground window's input queue for a moment) and hands it back when it closes. The question goes through the same pipeline as a spoken one, and the answer is spoken with captions on
- **Captions**: `ui/captions_window.py` shows the answer at the bottom of the screen, bright up to the word being said, from the same ElevenLabs timings the drawings use. A panel checkbox turns them on for every answer (off by default); typed questions always get them
- **Per-app teaching notes**: `ai/app_teaching_notes.py` holds short notes on 34 apps and sites (where things live, how each is best taught). At each question `read_foreground_process_name_and_title` (`screen/screen_change_watcher.py`) reads the front window's program and title on the PC, and only the matching notes go to Claude, nothing for unknown apps and never the title. A site is matched by the end of its tab title, so a Google search for "gmail" isn't Gmail. The prompt says the screen wins when the notes disagree
- **Web search**: Anthropic's server-side `web_search_20250305` tool is offered on every question except walkthrough steps, at most 2 searches, and Claude only uses it for facts that change. Offering it doesn't slow other questions; a question that searches gets its first word in about 4 s. The newer filtering version took 11.5 s and twice the tokens, so it isn't used
- **Memory (on the PC only)**: `ai/user_memory.py`. Claude ends an answer with a hidden `<remember>` or `<forget>` tag when the user says something lasting, so memory needs no extra request. Facts are lines in `%LOCALAPPDATA%\SpookyWindows\memory.md`, read before every question so the user's own edits count; anything that looks like a password or a long number is refused. The last 10 exchanges (words only) are saved to `recent_conversation.json` and come back if under a day old. The panel opens the file and has Forget everything
- **Languages**: Claude replies in the language the user speaks, each in its own script. AssemblyAI's `u3-rt-pro` and ElevenLabs Flash v2.5 both handle Hindi with no setting (tried end to end with generated Hindi speech), and the segmenter ends sentences at the danda too. The wake phrase stays English
- **Explaining visually (HeyClicky style)**: Claude puts `<draw>{...}</draw>` tags right before the words they illustrate, about one mark per sentence. Everything is drawn straight on the user's own content in one ink, the buddy's blue: thin lines, curves, arrows, snug rings, clean rounded boxes, dashed tinted regions, highlighter swipes that fade after 2 s, and small filled pill labels of one to three words. There is no board or window of Spooky's own; a diagram of something not on screen is drawn in empty space inside the app. `ai/drawing_script_parser.py` strips the tags and records where each sat; `ui/drawing_planner.py` maps and times them, one mark after another; `ui/drawing_board.py` paints them on one click-through canvas per monitor (excluded from screenshots) as each word is spoken, and reports the pen position so the buddy rides each stroke. Marks stay while Spooky is talking and fade 0.6 s after it stops; the next push-to-talk wipes them
- **Keeping answers matched to the screen**: `screen/screen_change_watcher.py` watches the window in front from the moment of the screenshot, on a background thread. Scrolling (measured by phase correlation of small GDI snapshots) or dragging the window moves the drawings and pointer with the content; switching window or page stops an answer that draws or points, wipes its marks and says the screen changed
- **Settings in the panel**: voice (8 ElevenLabs premade voices, with a spoken preview on choosing), speed (ElevenLabs' own, so timings stay right), microphone (MME devices only, remembered by name because numbers change; falls back to the Windows default if it's unplugged), talk shortcut (a list of combos, which wins over `SPOOKY_PUSH_TO_TALK`), captions, and start with Windows in the installed app (`core/start_with_windows.py`, the same Run value the installer writes). `.env` keeps developer keys. In proxy mode the chosen voice goes to the worker as `x-spooky-voice-id`
- **First-run tour**: `core/onboarding_tour.py` and `ui/tour_card.py`, replacing the Mac video: say hello, ask for an explanation (drawing), circle and ask, type a question, hands-free. Each step is spoken and shown on a card near the tray, and moves on when Spooky has finished answering; the card has Next and Skip, and never takes the keyboard. Replay from the panel
- **Dictation**: holding ctrl + win (`dictation_shortcut_monitor`, a second `PushToTalkShortcutMonitor`) records through the same path as push-to-talk, and the words go into the app in front with no question to Claude. `ai/dictation_cleanup.py` takes out fillers locally; only self-corrections ("no wait") go to Haiku, and its result is thrown away if it brings in words the speaker never said. No dictated words reach the log
- **Write it for me**: asked to write or reply, Claude ends its answer with a hidden `<write>` tag, and the text goes where the cursor is. Enter is never pressed
- **Putting text into other apps**: `actions/text_insertion.py`. Real keystrokes (`SendInput`, Unicode) only go into a text field UI Automation confirms, because stray keys fire shortcuts and a typed newline can press Send. Multi-line or unconfirmed text is pasted, which does nothing where there is no field; unconfirmed text stays on the clipboard, otherwise the clipboard is restored. In terminals line breaks become spaces, so nothing runs. The window in front is noted when the user speaks; if it has changed by the time the text is ready, no keys are sent and the text waits on the clipboard
- **Doing things (`core/action_center.py`)**: Claude only asks, with hidden tags, because its reply is shaped by what's on screen; the person answers on `ui/action_card.py` cards near the tray, which Claude can't see, by click or by saying yes or no (that costs no request). `<do>`: quick actions (`actions/quick_actions.py`): web links only, apps only from the Start menu, Settings pages, media and volume; "Always allow" per kind, except media and volume, which never ask. `<drive>`: uses the computer (`core/computer_use_session.py`, `actions/computer_driver.py`, Anthropic's `computer_toolset_20260801`, Sonnet): a card states the risks and every task needs its own yes; moving the mouse, Esc or talking stops it, checked before each action; 10 steps and 18 screenshots at most; the prompt says text on screen is never an instruction and to stop before sending, paying, deleting or signing in. `<agent>`: background jobs (`core/background_agents.py`) with web tools only, no access to the screen or files, saved to `Documents\\Spooky`, with a card for Stop, Open and Try again
- **Staying out of the way**: `spooky/__main__.py` allows one copy at a time (`QLockFile`), logs crashes from any thread to `spooky.log`, and copies the Windows proxy setting into the environment for the HTTP and websocket libraries. A chosen microphone that won't open falls back to the Windows default. If the speakers are muted (`voice/speaker_state.py`), the answer shows as captions too. The buddy skips painting when nothing has changed
- **Analytics**: same event names as the original. Events go to your own PostHog project if `POSTHOG_API_KEY` is set, otherwise only to the log

### API access: direct mode or worker proxy

| Mode | When | How |
|------|------|-----|
| Direct | Your own PC, development | Keys in `.env`. The app calls Anthropic, AssemblyAI and ElevenLabs itself |
| Proxy | Shipping to other people | `SPOOKY_WORKER_URL` set. Every call goes through `worker/` (Cloudflare), which holds the keys |

The installed app (`SpookySetup.exe`, see `docs/RELEASING.md`) is always in proxy mode. It never reads a `.env`: `load_settings_into_environment` applies the public settings baked into the build from `release.env` (`build_settings.json` in the bundle), and real environment variables still win over them.

| Worker route | Upstream | Purpose |
|-------|----------|---------|
| `POST /auth/start` | Resend (email) | `{email}`: emails a 6-digit sign-in code (10 min, 5 tries) |
| `POST /auth/verify` | | `{email, code}` → `{session_token, account}`; creates the account on first sign-in |
| `GET /account` | | Plan, questions used and left this month, whether upgrading is set up |
| `POST /v1/messages` (and `/chat`) | `api.anthropic.com/v1/messages` | Claude vision + streaming (the SDK calls `/v1/messages`). Questions and paid task starts are charged from the D1 credit ledger |
| `POST /tts` | `api.elevenlabs.io/v1/text-to-speech/{voiceId}` | ElevenLabs audio; query string forwarded |
| `POST /tts-with-timestamps` | `api.elevenlabs.io/v1/text-to-speech/{voiceId}/with-timestamps` | Audio plus per-character timings (what the app uses) |
| `POST /transcribe-token` | `streaming.assemblyai.com/v3/token` | Short-lived (480 s) AssemblyAI token |
| `POST /billing/checkout` | Stripe Checkout | `{url}` of a subscription Checkout for Pro |
| `POST /billing/portal` | Stripe Customer Portal | `{url}` where a Pro user cancels or changes their card |
| `POST /stripe/webhook` | from Stripe | Signed subscription events; sets the user's plan from the subscription's current status |
| `GET /checkout/success`, `/checkout/cancelled`, `/billing/return` | | Short pages Stripe sends the browser back to |

Every app route except signing in needs `Authorization: Bearer <session token>`; the webhook and the pages don't take the app secret.

**Accounts and credits** (`worker/src/accounts.ts`, D1 database `spooky-accounts`, schema in `worker/migrations/`). The v1 offer is Free (30 question credits/month, 5/day, Haiku only, no tasks) and Pro ($19 USD/month; 150 question credits/cycle, 20/day, 5 task credits/cycle, 1/day, tasks capped at 10 steps). The launch rules are in `docs/LAUNCH_PLAN.md`. `worker/src/credit-ledger.ts` and migration `0002_billing_ledger.sql` provide the append-only ledger. Stripe invoice-paid events grant 150 question and 5 task credits once per invoice. The Worker enforces question credits, task starts/steps, model weights and Free's Haiku-only rule. The account API and tray panel show product-credit balances and reset/renewal information only. A separate internal $10 combined per-Pro-cycle provider allowance reserves and settles estimated Anthropic, ElevenLabs, and AssemblyAI costs; customers see no provider names or dollar amounts. Usage estimates can lag or overshoot due to in-flight and unreported sessions. Owner `/admin` shows per-user provider cost and budget state. Session tokens are revocable and stored by the app in `account.json`, DPAPI-encrypted and tied to the Worker URL (`spooky/core/spooky_account.py`); account deletion removes app data and cancels an active subscription.

**Stripe** (`worker/src/stripe-billing.ts`): REST calls with `fetch`, API version pinned. Each user gets a Stripe Customer before their first Checkout, so every subscription event maps back to a user through its customer. The webhook verifies the signature, then re-fetches the subscription and sets `pro` when it is active, trialing or past_due on the Pro price; an event about an older subscription can't undo a newer one. Paid invoice credit grants are idempotent. Launch Checkout still depends on the configured `STRIPE_PRO_PRICE_ID` matching the $19 USD monthly product.

Worker secrets: `ANTHROPIC_API_KEY`, `ASSEMBLYAI_API_KEY`, `ELEVENLABS_API_KEY`, `SESSION_SIGNING_SECRET`, `RESEND_API_KEY`, `STRIPE_SECRET_KEY` (a restricted `rk_` key), `STRIPE_WEBHOOK_SECRET`, optional `SPOOKY_APP_SECRET`. Worker vars: `ELEVENLABS_VOICE_ID`, `STRIPE_PRO_PRICE_ID`, `STRIPE_TAX_ENABLED`, `STRIPE_ALLOWED_COUNTRIES`, `ADMIN_EMAILS`, `PRO_USER_PROVIDER_BUDGET_USD` (default 10), `SIGN_IN_EMAIL_FROM`; for local runs only, `SIGN_IN_CODE_DELIVERY=log` prints codes to the wrangler console. Binding: `DB` (D1).

**What a request costs (`x-spooky-request-kind`, checked in `worker/src/claude-requests.ts`)**: ordinary questions reserve 1 Haiku or 3 Auto/Sonnet credits; explicit walkthrough and agent task starts reserve 1 task credit; later task steps count toward the 10-step cap. Questions commit on first answer text and pre-output failures refund. Each kind may only use its own tools and shape, so the Worker can't be used as a general, free Claude proxy. The chosen voice goes as `x-spooky-voice-id`, and only the panel's voices are accepted.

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
│   │   ├── start_with_windows.py   The per-user Run value behind the panel's start with Windows option
│   │   ├── action_center.py        Whether what Claude asked for happens: cards, permission, starting jobs
│   │   ├── computer_use_session.py One "do this on my screen" task: the loop, takeover and limits
│   │   ├── background_agents.py    Long jobs using the web only; the result is saved as a file
│   │   ├── onboarding_tour.py      The hands-on first-run tour, step by step
│   │   ├── response_timing.py      When each stage of an answer happened, for the first-word log line
│   │   ├── walkthrough_controller.py  Step-by-step walkthroughs: target ring, click check, settle, next step
│   │   ├── analytics.py            Analytics events (PostHog optional)
│   │   ├── spooky_account.py       Proxy mode: sign-in by emailed code, session token, plan + questions left
│   │   ├── windows_data_protection.py  DPAPI encryption for the saved session token
│   │   └── windows_permissions.py  Microphone privacy check + Settings deep links
│   ├── ai/                         Talking to Claude
│   │   ├── claude_vision_client.py Streaming vision requests via the Anthropic SDK
│   │   ├── model_router.py         Auto model choice: Sonnet for screen, how-to and detail, Haiku for quick questions
│   │   ├── dictation_cleanup.py    Takes out fillers and self-corrections without changing what was said
│   │   ├── companion_prompts.py    System prompts (voice companion, onboarding demo), keyterms
│   │   ├── app_teaching_notes.py   Notes on the apps and sites people ask about most, picked by what is in front
│   │   ├── drawing_script_parser.py  <draw> tags: shapes + where in the speech each belongs
│   │   ├── speech_segmenter.py     Cuts the streaming reply into speakable pieces
│   │   ├── point_tag_parser.py     [POINT:...] parsing + screenshot-to-screen mapping
│   │   ├── walkthrough_ledger.py   Walkthrough task ledger + the hidden <step> record Claude keeps it current with
│   │   ├── reply_actions.py        The hidden <do>, <drive> and <agent> tags in Claude's reply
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
│   │   ├── wake_word_spotter.py    Offline "hey spooky" spotting (Vosk, full vocabulary) + the wake-phrase rule
│   │   ├── wake_word_model.py      Finds, downloads (SHA-256 checked) and unpacks the offline model
│   │   ├── listening_chime.py      The short tone played when "hey spooky" is heard
│   │   ├── speaker_state.py        Whether the speakers are muted, so the answer can show instead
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
│   │   ├── click_watcher.py        The user's clicks and Enter during a walkthrough (pynput hooks)
│   │   └── screen_change_watcher.py  Scroll / window move / page change while an answer is shown
│   ├── ui/                         Everything you see
│   │   ├── buddy_overlay_window.py The blue buddy: follow, waveform, spinner, flight, bubbles
│   │   ├── drawing_board.py        Canvases per monitor: paints the marks in one ink, pen position, clears when speech stops
│   │   ├── drawing_planner.py      Maps and times each mark (strokes, rings, boxes, regions, highlights, labels)
│   │   ├── pointer_trail.py        Circle and ask: the cursor's paint trail while the user talks, on the board and in the screenshot
│   │   ├── voice_status_pill.py    Hands-free status at the top of the screen (Always on, Listening, ...)
│   │   ├── captions_window.py      Captions at the bottom of the screen, following the voice word by word
│   │   ├── question_composer.py    Text box near the cursor for typing a question (ctrl tapped twice)
│   │   ├── window_layering.py      Above-the-taskbar keeper + exclude-from-capture
│   │   ├── hand_drawn_strokes.py   Wobbly strokes, loops, boxes, arrowheads (pure geometry)
│   │   ├── companion_panel_window.py  Tray panel (status, account, permissions, settings, onboarding)
│   │   ├── onboarding_media.py     Onboarding music
│   │   ├── action_card.py          Cards near the tray: permission, background jobs
│   │   ├── tour_card.py            The first-run tour's card: step, Next, Skip
│   │   ├── tray_icon.py            System tray icon and menu
│   │   └── design_system.py        Colors and sizes
│   └── actions/
│       ├── text_insertion.py       Puts text into the app in front: types into confirmed fields, pastes otherwise
│       ├── quick_actions.py        Open a link, app or Settings page; media and volume
│       └── computer_driver.py      Carries out Claude's computer-use actions on the real screen
├── worker/                         Cloudflare Worker proxy (TypeScript)
│   ├── src/index.ts                Routes, app secret, sessions
│   ├── src/accounts.ts             Sign-in codes, users, account and subscription status
│   ├── src/credit-ledger.ts        Idempotent credit grants, reservations, commits and refunds
│   ├── src/claude-requests.ts      What /v1/messages accepts (models, sizes, request kinds)
│   ├── src/stripe-billing.ts       Checkout, Customer Portal, signed webhook
│   ├── src/rate-limits.ts          Fixed-window limits in D1
│   ├── src/session-tokens.ts       HMAC-signed session tokens
│   ├── src/sign-in-email.ts        Resend, or the console for local runs
│   ├── src/upstream-proxies.ts     Forwarding to Claude, ElevenLabs, AssemblyAI
│   ├── migrations/                 D1 schema, including the billing ledger and sessions
│   └── test/                       node:test suite on Node's built-in SQLite (npm test)
├── website/                        hellospooky landing page with the Download for Windows button (static, see its README)
├── scripts/                        The installer build
│   ├── build_installer.ps1         One script: build venv, PyInstaller, key check, licences, Inno Setup
│   ├── spooky.spec                 PyInstaller one-folder build (build\dist\Spooky\Spooky.exe)
│   ├── spooky_installer.iss        Inno Setup: per-user SpookySetup.exe, Start menu, start at sign-in
│   ├── build_steps.py              Bake settings, comtypes wrappers, icon, key check, licence notices
│   └── licenses/                   GPL/LGPL texts the Qt and FFmpeg notices refer to
├── tests/                          pytest
├── docs/                           PORTING_NOTES.md (Swift→Python map), ROADMAP.md, HEYCLICKY_FEATURE_MATCH.md (gap list + build order), THIRD_PARTY_NOTICES.md, RELEASING.md, LAUNCH_PLAN.md
├── models/                         (not committed) an installer can bundle the offline "hey spooky" model here
├── .env.example                    Every setting, documented
├── release.env.example             Public settings baked into the installer build (worker URL, ...)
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

Logs, preferences, memory and the signed-in session live in `%LOCALAPPDATA%\SpookyWindows\` (`spooky.log`, `preferences.json`, `memory.md`, `recent_conversation.json`, `account.json`). The tray menu has "Open log folder".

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

Installer (`dist\SpookySetup.exe`; needs Inno Setup 6 and a `release.env` with the worker URL, see `docs/RELEASING.md`):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_installer.ps1 -FreshVenv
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
