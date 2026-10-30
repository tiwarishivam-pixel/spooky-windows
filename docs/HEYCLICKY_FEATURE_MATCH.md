# HeyClicky feature match

A feature-by-feature comparison of HeyClicky (the commercial macOS app grown from open-source Clicky) with Spooky for Windows, and the order to build the gaps in.

**Sources, public only, checked on 2026-10-24 and again on 2026-10-29 (Windows v1.1.1 to v1.1.3):** the landing page and FAQ (heyclicky.com), the trust page (heyclicky.com/trust), and the full public changelog (heyclicky.com/changelog, v1.0 of Apr 6, 2026 to v1.1.1 of Oct 23, 2026). HeyClicky's app was not downloaded, installed or decompiled, and no reverse-engineering tools were used. Every HeyClicky behaviour below is described in our own words from what those pages say; the version in brackets is the release that shipped or changed it. Where HeyClicky's pages are silent, the row says so instead of guessing.

**What HeyClicky says it runs on** (useful for latency and cost comparisons): a realtime speech-to-speech voice model (`gpt-realtime-2.1`, v1.0.33), a router between a fast model and a deeper one (v1.0.45, v1.0.47), Claude Fable 5 as the screen model for a while (v1.0.31), GPT-6 Luna for its helpers with GPT-6 Sol for deep answers (v1.0.52), a bundled Codex for agents (v1.0.31, v1.0.48), and a native computer-use driver (v1.0.48). Everything is processed in the cloud through Anthropic or OpenAI (trust page).

**The market fact that matters most (updated 2026-10-29):** HeyClicky shipped its **first Windows release (v1.1.1) on Oct 23, 2026**, for Windows 10 and 11, with 2D and 3D drawings and background agents. On Oct 24, v1.1.2 and v1.1.3 added self-updating in the background, a small signed installer that is the same file every release (so Windows stops warning about it), and fixes for PCs whose system language writes numbers with commas. Spooky is no longer first on Windows, so a signed installer with auto-update is now a launch requirement, and the case for Spooky rests on what it does better (see the end of this file).

## How to read the tables

- **Spooky status**: **Done**, **Partial**, **Missing**, **In progress** (another session is building it), **Ahead** (Spooky already does more than HeyClicky describes), **Not planned**. File paths are relative to `spooky/`.
- **Effort** for one developer working with Claude Code: **S** up to 2 days, **M** 3 to 10 days, **L** more than 2 weeks.
- **Priority**:
  - **P0**: part of HeyClicky's core "teach me on my screen" experience. Build first.
  - **P1**: needed to sell Spooky as a subscription, or for everyday parity.
  - **P2**: parity that can wait until P1 ships.
  - **P3**: wait and see (HeyClicky paused it, or it adds little on Windows).
  - **–**: not planned.

## 1. Talking and voice

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Ask out loud, it sees the screen and answers aloud | The original product: hold the hotkey, talk, it looks at your screen and replies by voice (v1.0) | **Done**: `core/companion_manager.py`, `ai/claude_vision_client.py`, `voice/elevenlabs_tts_client.py` | None | – | – |
| Fast first word | Realtime voice surface became the default for voice and typed input (v1.0.21); voice harness rewritten for speed (v1.0.45); sessions and network paths warmed before you speak (v1.0.46); answer starts a couple of seconds after you let go (v1.1.1) | **Measured**: every answer logs `First word … after the question` split into transcript, screenshot, Claude and voice (`core/response_timing.py`); the system prompt is cached; replies are spoken sentence by sentence while Claude writes (`ai/speech_segmenter.py`); "okay, one sec" after 0.9 s (`voice/spoken_acknowledgements.py`). In a test with a made-up app: Claude's first text in 1.7 to 1.9 s, first word of a walkthrough step about 2.1 to 2.3 s after the request | Collect the log line from real use and tune the slowest stage; the target is 2 s | S (measure) / M (tune) | P0 |
| Automatic fast/deep model choice | A small router sends quick questions to a fast model and deep or screen-heavy ones to a frontier model; the user never picks (v1.0.26, v1.0.45, v1.0.47) | **Done**: Auto in the panel (the default) routes with plain word rules (`ai/model_router.py`): screen, how-to, detail (at medium effort), long questions and short follow-ups to a deep answer go to Sonnet 5.5; quick general questions to Haiku 5.5. Measured: Haiku was not faster to its first word, so the gain is cost (about a twentieth per answer) | Check the routing from real transcripts; a misrouted screen question on Haiku still sees the screenshot | M | P0 |
| Long answers not cut off | Removed a hard 60 s timeout so deep answers can take minutes (v1.0.47) | **Partial**: 120 s request timeout, 4096 output tokens (`ai/claude_vision_client.py`) | Fine for talk; raise or remove for walkthrough planning and agents | S | P2 |
| Voice picker | Voice picker with spoken previews (v1.0.21); many new voices including kid-friendly ones (v1.0.15) | **Done**: 8 premade voices in the panel, each previewed on choosing; the worker accepts only those | None | S | P1 |
| Voice speed | 0.5x to 1.5x in Settings → Voice (v1.0.45) | **Done**: slower, normal, faster through ElevenLabs' speed setting, which keeps the drawing timings right (measured) | HeyClicky's range is wider (0.5x to 1.5x); ElevenLabs allows 0.7 to 1.2 | S | P2 |
| Talks like a person | Fewer greetings and fillers (v1.0.45); calmer, web lookups no longer narrated (v1.0.46); full reply spoken, not a shortened one (v1.0.19) | **Done**: prompt rules for short, spoken-style answers with no closing questions (`ai/companion_prompts.py`) | Keep tuning from real transcripts | – | – |
| Looks things up on the web | Mentioned as silent web lookups (v1.0.46) | **Done**: the server-side web search tool on every question except walkthrough steps; silent, at most 2 searches | None | S | P1 |
| Knows the date and time | Knows the real current time on every turn (v1.0.48) | **Done**: every question carries the local date, time and time zone (`ai/claude_vision_client.py`) | None | S | P1 |
| Many languages | Speaks 70+ languages (v1.0.26) | **Done**: replies in the language spoken, no setting; Hindi tried end to end through AssemblyAI, Claude and ElevenLabs. AssemblyAI lists 18 languages and ElevenLabs Flash 32, so HeyClicky's 70+ is wider | If a wanted language isn't transcribed, AssemblyAI's `whisper-rt` covers 99. The wake phrase is English only | M | P1 |
| Captions | Optional captions at the bottom of the screen while it talks; typed questions that get a drawing answer in captions (v1.1.1) | **Done**: `ui/captions_window.py`, a panel checkbox, following the voice word by word from the ElevenLabs timings; always on for typed questions | None | S | P0 |
| Typed questions | Double-tap Control opens a text box (opens instantly since v1.0.23); typed replies stream as text and are read aloud (v1.0.33) | **Done**: ctrl tapped twice or the tray menu opens `ui/question_composer.py`; same pipeline, spoken with captions. Tried on the real desktop: it takes the keyboard from a background start and hands it back | HeyClicky also streams typed replies as text you can copy; Spooky shows them as captions only | M | P0 |
| Links open directly | Links in an answer (YouTube, Maps, searches) open instead of being read out (v1.0.23) | **Done**: `<do>` open_url, after asking | None | S | P2 |
| Muted speakers | A reply that would play into a muted speaker goes to the clipboard, with a one-click volume fix (v1.0.48) | **Done**: `voice/speaker_state.py`: the answer shows as captions with a short note | HeyClicky also offers an unmute button | S | P2 |
| Honest about its models | Says which models it actually uses when asked (v1.0.24) | **Missing** | One prompt line | S | P3 |

## 2. Listening and hands-free

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Push-to-talk | Control + Option (v1.0); dropped-request bugs fixed (v1.0.42) | **Done**: ctrl + alt, cancelled when another key joins in (`voice/push_to_talk_shortcut_monitor.py`) | None | – | – |
| No lost first words | Fixed a cold-start race where the first turn ran before speech was heard (v1.0.48) | **Done**: audio buffered until the websocket is ready (`voice/transcription/assemblyai_streaming_provider.py`) | None | – | – |
| Always-on conversation | Triple-tap Control starts always-on mode (v1.0.26). **Headphones only since v1.0.31** because it was too broken on speakers; still called experimental | **Ahead**: triple-tap ctrl or tray toggle, works on laptop speakers because echo is cancelled locally (`voice/hands_free_listener.py`, `voice/echo_canceller.py`, `voice/speech_turn_detector.py`) | Keep proving it on real laptops; it is a selling point | – | – |
| Talk over it to interrupt | Barge-in during always-on (v1.0.22); echo cancellation so you can interrupt over speakers (v1.0.24), later limited to headphones (v1.0.31) | **Done**: barge-in through WebRTC AEC3 with the 8 dB rule | Barge-in stays off until the canceller has heard 8 s of Spooky after launch; shorten that | S | P2 |
| Wake word | None described: only the hotkey, triple-tap, and saying "heyclicky agent" while holding the hotkey (FAQ), which v1.0.12 made unnecessary | **Ahead**: hands-free answers only after "hey spooky", a loose check offline on the PC (`voice/wake_word_spotter.py`), then the transcript has to confirm it, as with Alexa; talk that doesn't sound like the phrase never leaves the PC | Try it with real voices and rooms | – | – |
| Listening / thinking / speaking status | Shown in the notch | **Done**: `ui/voice_status_pill.py` | None | – | – |
| Choose the microphone | Microphone selection in Settings (v1.0.16) | **Done**: a list of present microphones, remembered by name, falling back to the Windows default when unplugged | None | S | P1 |
| Follow up on a task by voice | Hold the voice keys while pointing at an agent's card to answer it (v1.0.53) | **Missing** (no agents yet) | Comes with section 7 | – | P2 |

## 3. Pointing

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Buddy flies to and points at a control | The buddy next to the cursor points at things (v1.0) | **Done**: `[POINT]` tag, bezier flight (`ai/point_tag_parser.py`, `ui/buddy_overlay_window.py`) | None | – | – |
| Pointing precision | Not described | **Ahead**: snaps to the real control found by Windows UI Automation, or asks again on a zoomed full-resolution crop (`ai/pointing_refiner.py`, `screen/ui_automation_lookup.py`) | None | – | – |
| Target rings | Rings around targets in the first guided version (v1.0.21) | **Done**: rings in `ui/drawing_planner.py` | None | – | – |
| Hide the floating buddy | "Dock cursor", later renamed "Hide floating cursor": the buddy stops following you (v1.0.15, v1.0.53) | **Done**: "Show Spooky" toggle with transient mode (`ui/companion_panel_window.py`) | None | – | – |
| Cursor look | Cursor customization page and colour picker (v1.0.31, v1.0.34) | **Missing**: one blue buddy (`ui/design_system.py`) | Colour choice; buddy and ink share it | S | P2 |
| Right monitor after rearranging displays | Fixed the cursor landing on the wrong monitor (v1.0.29) | **Done** in design: all coordinates are Qt global logical pixels, re-read per screenshot | Test plugging and unplugging a monitor mid-session | S | P2 |

## 4. Drawing and teaching

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Draws on screen while it explains | Draws directly on screen to teach (v1.0.26); hand-drawn, Excalidraw-like shapes (v1.0.40); no 3-shape cap (v1.0.32) | **Done**: one blue ink straight on the content, timed to the words (`ai/drawing_script_parser.py`, `ui/drawing_planner.py`, `ui/drawing_board.py`, `ui/hand_drawn_strokes.py`) | None | – | – |
| Highlights fade, drawings clear | Highlighted areas vanish after 2 s; other drawings stay while it talks and clear when it stops (v1.0.31) | **Done**: highlights fade after 2 s, marks fade 0.6 s after speech ends | None | – | – |
| Drawings stay on the content | Not described | **Ahead**: scroll and window moves carry the drawings along; a page change stops the answer (`screen/screen_change_watcher.py`) | None | – | – |
| Explanation cards with real photos | Explanations land on small cards with real photos (v1.1.1) | **Missing** | Click-through card window next to the drawing; image search (through the worker, so keys stay server-side) | M | P1 |
| 3D models | For real objects (an engine, a molecule, a building) it builds a 3D model you can drag and click to ask about a part (v1.1.1) | **Missing** | Needs a 3D source (generated scene or model library) and a Qt 3D or web view; click a part → new question with that part's name | L | P2 |
| Per-app teaching knowledge | Skill files picked by the program you're in sharpen the guidance (v1.0.26); teaching skills for 89 apps with website matching (v1.0.28). The separate community Skills library was paused in v1.0.49; whether the per-app teaching notes stayed is not stated | **Done**: `ai/app_teaching_notes.py` has notes on 34 apps and sites, picked by the front window's program or the end of a browser tab's title | HeyClicky had 89. Add more as real use shows what people ask about | M | P0 |

## 5. Walkthroughs

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Step-by-step guidance | First guided walkthroughs with rings and narration (v1.0.21); a step-by-step teacher that notices when you click where it said and moves on (v1.0.26) | **Done**: `core/walkthrough_controller.py` points at each step, rings the target and moves on when the user clicks it | Try it with real apps | L | P0 |
| Click detection | Detects your click on the target (v1.0.26) | **Done**: pynput mouse hook (`screen/click_watcher.py`) plus the target control's exact UI Automation edges | Try it with real apps | M (part of the loop) | P0 |
| Length | Capped at 5 steps, raised to 15 (v1.0.48) | **Ahead**: no cap; each step sends only the task ledger (`ai/walkthrough_ledger.py`) and a fresh screenshot | Try it with real apps | – | P0 |
| Keeps its place | Remembers the goal and finished steps across a "continue" pause (v1.0.48); a running log stops loops back to visited pages (v1.0.53) | **Ahead**: the ledger (goal, plan, done steps, failed attempts) is saved after every step; "continue" resumes even after a restart | Try it with real apps | – | P0 |
| Waits for slow pages | Waits for a slow page to finish loading before looking again (v1.0.53) | **Done**: waits until the screen has stopped changing for 0.5 s (at most 6 s) before looking again | Try it with real apps | S | P0 |
| Starts where you are | Asks what you already have instead of assuming a blank start; never repeats a step that just failed (v1.0.53) | **Done**: prompt rules (ask what they have, start where the screen shows they are) plus failed attempts in the ledger | Try it with real apps | S | P0 |
| Lets go of the cursor | After an off-target click the cursor no longer stays stuck (v1.0.53) | **Done** in design: the buddy is its own window and never holds the real cursor | Keep it true inside walkthroughs | – | P0 |

## 6. Spatial context and screen highlight

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| You draw to show it | Draw on screen while asking (v1.0.25), launched as "spatial context": a paint trail follows the cursor while you talk, so you can circle or scribble on the thing you mean (v1.0.33) | **Done**: `ui/pointer_trail.py` paints the cursor's trail while the user talks, on the canvas and into the screenshot, and the image's label says where it is. Asked with real Claude, it picked the circled note and button and read the underlined note, 3 of 3 | Try it on real apps and with hands-free | M | P0 |
| Remembers earlier screens | Can look back at the page you just left (v1.0.53); remembers what was on screen earlier in the conversation (v1.1.1) | **Done**: the previous question keeps its screenshots for 10 minutes, labelled "earlier screen" (`ai/claude_vision_client.py`) | HeyClicky may keep more of the conversation; widen it if real use asks for that | S | P0 |
| Whole-document reading | Reads the entire PDF, file or web page you ask about, not just the visible part (v1.0.47, most requested) | **Missing** | Browser URL via UI Automation then fetch; file path from the foreground window then text extraction (PDF, DOCX); send as a document block | M | P1 |
| Drop or paste files | Drag files onto the notch and chat about them (v1.0.23); attach or paste files and images (v1.0.49) | **Missing** (no window to drop on) | Drop target on the panel or buddy; comes naturally with a Home window | M | P2 |
| Only the useful screenshot | Stops attaching screenshots of its own Home window and drops old screenshots from long chats (v1.0.51) | **Done**: Spooky's windows are excluded from capture (`ui/window_layering.py`) | None | – | – |
| Sees its own windows when asked | Can now see its own Skills Library when you ask about it (v1.0.48) | **Missing** by design (exclusion) | Only matters once Spooky has a Home window | S | P3 |

## 7. Agents, computer use and connectors

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Quick voice actions | Voice commands that act: play a song on Spotify, open a dashboard, read the calendar (v1.0.21, v1.0.22, v1.0.26) | **Done**: `actions/quick_actions.py`: links, apps from the Start menu, Settings pages, media, volume | Reminders and light or dark mode aren't there | M | P1 |
| Permission before acting | Asks Allow once / Always allow / Not now, by click or voice (v1.0.49); a yes covers one conversation (v1.0.52); answering doesn't cost a message (v1.0.53); acts on writes but confirms deletes, emails and money (v1.0.25) | **Done**: `core/action_center.py`: Allow once, Always allow, Not now, by click or voice, and answering costs nothing. Using the computer needs a yes per task | A yes doesn't yet cover a whole conversation | M | P1 |
| Drives the computer | Moves the mouse and types in a Mac app while you watch after you say yes; moving the mouse, talking or Escape hands control back (v1.1.1). Background clicks stay in the target window and never move your cursor (v1.0.48, v1.0.52) | **Built, tried only on a made-up app**: `core/computer_use_session.py`; mouse, Esc or talking stops it. The real mouse driver has unit tests but hasn't run on a real desktop yet | Try it on real apps, watched. Background clicks through UI Automation aren't done | L | P1 |
| Background agents | Voice-started agents for long tasks (v1.0.10); intent is detected, no keyword (v1.0.11, v1.0.12); 5 s cancel window (v1.0.12); cards with progress, stop and retry (v1.0.43, v1.0.49); says aloud when done (v1.0.52); stopping within 10 s is free (v1.0.53); asks one short set of questions instead of guessing (v1.0.53) | **Done**: `core/background_agents.py`: web tools only, cancel window, card with Stop, Open and Try again, says when it's ready | No follow-ups on a finished job, and no local files or apps | L | P1 |
| Hand-off to jobs | Bigger asks become a job with its own window hanging from the notch, showing plan and result (v1.1.1) | **Partial**: long requests become background jobs | No window showing the plan while it works | – | P1 |
| Works in your own browser | A Chrome extension lets agents work in your signed-in Chrome, in their own tab group (v1.1.1); separate window on your signed-in profile (v1.0.49); one window per task (v1.0.53) | **Missing** | Chrome extension talking to Spooky over native messaging, or Chrome's DevTools protocol on a separate profile | L | P2 |
| App connectors | Google Workspace, read-only email by default (v1.0.11); Notion, Linear, Slack and more (v1.0.15); Calendar from voice (v1.0.21); several accounts per app with labels (v1.0.53) | **Missing** (`docs/ROADMAP.md` feature 7) | MCP connectors through the Claude API, OAuth handled by the worker | L | P2 |
| Your own tools (MCP) | Custom MCP servers by URL or local command (v1.0.49); tokens checked against the server, not just saved (v1.0.51) | **Missing** | Same MCP plumbing; local command servers run on the PC | M | P2 |

## 8. Routines and suggestions

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Routines | Repeat tasks set up by asking (v1.0.49, v1.1.1); run while the app is open, catch up once after sleep, wait for the network, pause after three failures (v1.0.49 to v1.0.51); quiet at the usage limit (v1.0.53) | **Missing** (`docs/ROADMAP.md` feature 14) | Scheduler on top of background agents | M | P2 |
| Suggestions | Morning ideas built from connected apps and web research (v1.0.49), refreshed to the last two days (v1.0.52), no repeats (v1.0.53). **Paused in v1.1.1** | **Missing** | Wait until HeyClicky shows a version people keep | L | P3 |
| Proactive agents | Watched local activity to suggest agents (v1.0.33); **removed** after privacy complaints, local data deleted (v1.0.39, v1.0.46) | **Not planned** | – | – | – |

## 9. Memory

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Remembers you across days | Two files, one for habits and preferences and one for the current project, fed to the voice and the agent (v1.0.33); remembers conversations from day to day (v1.1.1); memory sections no longer cut off (v1.0.53) | **Done**: `ai/user_memory.py`, a plain file on the PC plus the last conversation if under a day old; tried with real Claude: remembers, recalls, forgets, refuses a password | HeyClicky splits profile and current project; one file so far | M | P1 |
| Longer recent history | 40 recent messages, up from 20, plus the onboarding interview (v1.0.49) | **Partial**: 10 exchanges | Raise with prompt caching once screenshots are trimmed | S | P1 |
| Remembers feedback about itself | "You talk too much" is remembered (v1.0.52) | **Done**: "you talk too much" lands in the memory file | None | – | P1 |
| Notes wiki | A personal notes wiki (v1.0.12), **removed** (v1.0.21) | **Not planned** | – | – | – |

## 10. Dictation

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Dictate into any app | Hold Fn + Control, speak, text streams into the focused field in about 450 ms; double-tap for hands-free dictation (v1.0.37); faster engine (v1.0.34) | **Done**: hold ctrl + win; the words go in when you let go, not as you speak | HeyClicky streams as you talk and has a double tap for hands-free dictation | M | P1 |
| Clean-up pass | Separate speech-to-text and clean-up models (v1.0.38); no em dashes (v1.0.39); no invented or reworded text (v1.0.47); nothing made up from a near-silent tap (v1.0.51) | **Done**: `ai/dictation_cleanup.py`; fillers go locally, self-corrections through Haiku with a check that rejects invented words | None | S | P1 |
| Personal dictionary | Correct a word within about 20 s and it joins your dictionary (v1.0.37) | **Missing** | Watch the field through UI Automation after insertion; feed corrections into AssemblyAI keyterms | M | P2 |
| Works everywhere | Electron and Chromium apps, WeChat (v1.0.47); typing preferred over clipboard (v1.0.34); keyboard-layout-aware paste, clipboard restored, hidden from clipboard managers, newlines collapsed in terminals (v1.0.48) | **Done in design**: `actions/text_insertion.py` types or pastes, restores the clipboard, asks clipboard history to skip it, and can't run terminal commands. Tried on a Qt text field | Try Chrome, Office, Electron and an administrator app | M | P1 |
| Long sessions | Over 10 minutes saved reliably with a local backup; a call or mic change keeps what was said (v1.0.47) | **Missing** | Transcript journal on disk | S | P2 |
| Languages | 50+ languages, auto-detected (v1.0.37) | **Missing** | Same language work as section 1 | – | P2 |
| Write it for me | "Type a reply to this person here": reads the screen and writes a draft in your voice into the field (v1.0.12, v1.0.37) | **Done**: the hidden `<write>` tag, from the screen and memory; never sends | Try on real mail and chat apps | M | P1 |

## 11. Notch and Home UI

Windows has no notch. Spooky's equivalents are the tray icon, the tray panel and the status pill at the top centre.

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| One home for the app | The notch became the only home, menu-bar icon removed (v1.0.15, v1.0.21, v1.0.27); a smaller notch with a hover peek (v1.0.52); Home, chat and Settings all in the notch (v1.1.1) | **Done** the Windows way: tray icon and panel (`ui/tray_icon.py`, `ui/companion_panel_window.py`), status pill (`ui/voice_status_pill.py`) | The pill could grow into a hover peek later | – | P3 |
| Chat history window | Home: full chat, files, document previews (v1.0.49); resizable (v1.0.51); drafts kept (v1.0.50); copyable text (v1.0.52) | **Missing** | Qt Home window with chat history and a text box | L | P2 |
| Named helpers | A small team of "Clickys", each with name, face, memory, chat and file folder, made by describing the job (v1.0.49); several in one ask (v1.0.51); face styles that react while listening and talking (v1.0.49) | **Missing** (`docs/ROADMAP.md` feature 13) | Only after agents and memory exist; HeyClicky built it because it found agents under-used | L | P3 |
| What's new after an update | A "see what's new" card after updating; changelog linked from Settings (v1.0.48) | **Missing** | Comes with auto-update | S | P2 |
| Start with Windows | Implied by a login-item fix (v1.0.53) | **Done**: panel option in the installed app (`core/start_with_windows.py`), same value as the installer's | Not tried on an installed copy yet | S | P1 |

## 12. Onboarding

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Hands-on tutorial | About two minutes of doing: say hello, watch it draw, circle something and ask, draft an email reply by voice, try dictation (v1.0.40); shorter tour showing driving and dictation, ending with a drawing (v1.1.1) | **Done**: `core/onboarding_tour.py`, five steps of doing: hello, a drawing, circle and ask, typing, hands-free | HeyClicky also shows dictation and driving; add those steps when they're built | M | P0 |
| Get-to-know-you interview | Four quick questions about you and your work (v1.0.49); skippable by voice (v1.0.51) | **Missing** | Feeds the memory files | S | P2 |
| Replay the tour | Replay option in Settings (v1.0.51) | **Done**: panel has replay onboarding | Point it at the new tour | – | – |
| Permissions | Setup with fewer duplicate prompts (v1.0.49) | **Done**: Windows only needs the microphone; live check and Settings link (`core/windows_permissions.py`) | None | – | – |
| Onboarding video | Shows the Mac app | **Removed**: the tour replaces the Mac video | None | S | P1 |

## 13. Settings

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Settings in the app | Apps, account, voices and shortcuts inside Home (v1.0.49) | **Done**: voice, speed, microphone, shortcut, captions, hands-free, model and memory are in the panel; `.env` keeps developer keys | None | M | P1 |
| Shortcuts your way | Customizable shortcuts including double-tap modifiers (v1.0.11); any held combo or a double-tap for each shortcut (v1.0.48) | **Partial**: a list of held combos in the panel | HeyClicky records any combo; typed questions and hands-free keep their fixed taps | M | P1 |
| Settings by voice | "Talk slower", "stop announcing yourself" takes you to the right setting; can say how much of your plan is used (v1.0.52) | **Missing** | Tool calls that change preferences, with a spoken confirmation | M | P2 |
| Updates | Check for updates without closing Home; update button when ready (v1.0.53) | **Missing**: no installer or updater yet (`docs/ROADMAP.md` other items) | Installer plus auto-update | M | P1 |
| Bug reports with logs | In-app bug reports include logs (v1.0.23) | **Partial**: "Open log folder" in the tray, optional feedback link | Zip the log and attach it to the feedback form | S | P2 |

## 14. Reliability and audio

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Microphone failover | A stuck microphone fails over to the built-in one and says so (v1.0.48); recovers when the device disappears (v1.0.29); switches mic when the laptop lid closes (v1.0.53) | **Partial**: a chosen mic that's missing or won't open falls back to the Windows default; a recording gone silent is reopened | Windows' default changing mid-recording isn't watched, and the user isn't told in the pill | M | P1 |
| Bluetooth headsets | Follows Bluetooth route changes (v1.0.23); playback pre-rolls so a cold link doesn't swallow the start, profile switch waits for silence (v1.0.48, v1.0.49) | **Missing** (untested) | On Windows, opening a Bluetooth headset's mic drops it to the low-quality hands-free profile; test, pre-roll silence, prefer the laptop mic when the headset is only for listening | M | P1 |
| Pro audio interfaces | Fixed interfaces that captured silence due to a sample-format mismatch (v1.0.48) | **Unknown** | Test a USB interface; resample in Python if 16 kHz int16 isn't offered | S | P2 |
| Network trouble | Notices a silently dead connection and reconnects without blaming the mic (v1.0.53); works on strict corporate networks (v1.0.42); reroutes around region blocks (v1.0.43, v1.0.47); clear message when a provider is blocked (v1.0.51) | **Partial**: Windows' proxy setting is used; if a connection dies, a deadline delivers what was heard | No reconnect mid-question. The proxy path hasn't been tried on a real office network | M | P1 |
| Sleep, wake and display changes | No freezes after sleep, display or headphone changes (v1.0.51, v1.0.53); crash on wake fixed (v1.0.20) | **Unknown** | Test sleep and resume, monitor hot-plug, audio device changes | S | P1 |
| One copy at a time | A second copy refuses to start, so answers aren't heard twice (v1.0.53) | **Done**: `QLockFile` in `spooky/__main__.py`, surviving a crash | None | S | P1 |
| No keyboard freezes | Fixed a system-wide keyboard freeze (v1.0.24); shortcuts like Control+C no longer count as a double tap (v1.0.53) | **Partial**: taps only count when nothing else is pressed. Windows drops a low-level hook that answers too slowly | Make sure the hook callback only queues work; test under heavy load | S | P1 |
| Low idle CPU | Removed an always-running animation (v1.0.47); Home idles at 3 to 5% CPU (v1.0.49) | **Improved**: measured about 20% of one core (2.5% of the CPU on 8 cores) with hands-free on; the buddy no longer repaints when nothing changed | Measure again from real use | S | P1 |
| Crash reports | Sentry for crash reports (trust page) | **Partial**: crashes on any thread go to the log | Sending them needs a Sentry account, opt-in | S | P1 |
| Quiet when busy | Silent during calls and screen sharing (v1.0.51, v1.0.52); morning hello holds during Focus (v1.0.49) | **Missing** (`docs/ROADMAP.md` feature 16) | Detect other apps using the mic (Windows capability-access registry), Focus Assist / Do Not Disturb state | M | P2 |
| Screen recordings | Fixed screen recordings and window captures coming out blank or covered by its cursor layer (v1.0.51, v1.0.52, v1.1.1) | **Done**: Spooky's windows are invisible to capture | Add a "show Spooky in recordings" switch so creators can record Spooky teaching | S | P2 |

## 15. Privacy

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Screen seen only on request | Looks at the screen only when you press the hotkey (FAQ, trust page) | **Done**, with one difference to state clearly: while an answer is on screen, `screen/screen_change_watcher.py` compares tiny snapshots of the front window locally and never uploads them; hands-free sends nothing until speech is detected | Say this on the privacy page | S | P1 |
| What is stored | Raw screenshots discarded; the AI-written screenshot analysis and your prompt are kept (trust page) | **Ahead**: Spooky and its worker store nothing (`worker/src/index.ts` only forwards) | Keep it that way when accounts arrive; memory stays on the PC | – | – |
| Local processing | Nothing runs locally, everything goes to the cloud (trust page) | **Ahead**: echo cancelling, speech detection, UI Automation, scroll tracking and drawing all run on the PC | Say so on the website | – | – |
| No training on your data | Neither HeyClicky nor its providers train on it (trust page) | **Done** by the Anthropic API's terms | State it on the privacy page | S | P1 |
| Nothing in the background | No keystroke, clipboard, file or screen tracking; quitting leaves nothing running (trust page) | **Done**: no tracking; quitting ends every thread | None | – | – |
| Analytics | PostHog for product analytics, Sentry for crashes, neither sees the screen (trust page) | **Done**: optional PostHog, same event names (`core/analytics.py`) | Add crash reporting under the same rule | – | – |
| Delete account and data | Permanent deletion in Settings (v1.0.32), also analytics data (v1.0.45) and the marketing list (v1.0.51) | **Not needed yet**: no accounts | Required the day accounts launch | S | P1 |
| Credentials | Sign-in credentials in the macOS Keychain (v1.0.47) | **Partial**: developer keys in `.env`; proxy mode keeps provider keys on the worker | Store the user's sign-in token in Windows Credential Manager (`keyring`) | S | P1 |

## 16. Plans and billing (for the subscription plan)

The owner plans subscription credits, so `docs/ROADMAP.md`'s old "paid plans not planned" note no longer holds. HeyClicky's public model, for reference:

- **Free**: 25 talk messages and 25 agent messages a month, some dictation. **Pro** $20/month: unlimited talk and dictation, 150 agent messages. **Max** $100/month: unlimited talk and dictation, 1,000 agent messages. Yearly is 20% off (v1.0.29); students get 50% off the first Pro month (landing page); rupee pricing with UPI (v1.0.41); a team plan v0 (v1.0.44); referrals pay 25% of a friend's plan for 12 months (v1.0.52).
- Talk always keeps working at the limit; only agent messages pause (FAQ). Long agent tasks ask before using more messages, with an "Always approve" option (v1.0.31, v1.0.48, v1.0.53). Onboarding has its own allowance (v1.0.49).

| Feature | HeyClicky | Spooky status | Gap | Effort | Priority |
|---|---|---|---|---|---|
| Accounts and sign-in | Sign-in, plan shown in the app, keeps checking after payment (v1.1.1) | **Built, tested in Stripe test mode, not deployed**: sign-in by emailed code, plan shown in the panel | Deploy it | M | P1 |
| Usage metering | Talk and agent messages counted per month; plan usage visible | **Built, not deployed**: `worker/src/accounts.ts`, with a credit per question or task and limits on tasks | Deploy it | M | P1 |
| Checkout | Monthly and yearly, UPI in rupees | **Built, tested in Stripe test mode, not deployed**: Stripe Checkout and Customer Portal | Live Stripe keys; UPI isn't there | M | P1 |

## Build plan

### Stage 1: match "teach me on my screen" on Windows (all P0)

This is HeyClicky's core demo and what its landing page sells. Order matters: each step reuses the one before it.

1. **Measure latency and add the fast/deep router.** Log key-release-to-first-audio on every turn; send quick questions to Haiku 5.5 and screen-heavy or "go deeper" ones to Sonnet 5.5. Cheap, and it sets the cost per subscriber. (M)
2. **Screen memory.** Keep the last one or two screenshots in the conversation so "what did that page say?" and "and this one?" work. (S)
3. **Spatial context.** While the talk key is held, the cursor leaves a paint trail on the existing drawing canvas; the screenshot carries it. (M)
4. **Captions and typed questions.** Captions from the ElevenLabs timings; a small composer for typed questions with the same pipeline. Needed for quiet places and for accessibility. (M)
5. **Per-app teaching notes.** Detect the foreground app or site and add its notes to the prompt; write notes for the 20 most-asked Windows apps. (M)
6. **Walkthroughs with the task ledger.** Plan, point and draw one step, detect the click through the mouse hook and UI Automation, wait for the screen to settle, update the ledger, repeat. No step cap, saved to disk, never repeats a failed step. (L)
7. **Hands-on Windows tour.** Two minutes: hello, a drawing, circle and ask, hands-free on speakers, a typed question, and the first walkthrough step. Replaces the Mac video. (M)

### Stage 2: ready to sell (P1)

8. **Shipping basics.** Installer, auto-update, start with Windows, single instance, crash reports, idle CPU check. (M)
9. **Settings in the panel.** Voice picker with previews, microphone picker, language, shortcut recorder; `.env` keeps only developer keys. (M)
10. **Reliability.** Microphone failover, Bluetooth headsets, websocket reconnect and proxy support, sleep/wake and monitor hot-plug tests. (M)
11. **Accounts, metering and checkout.** Per-user tokens and usage counts in the worker, Stripe plus Razorpay/UPI, usage in the panel, account deletion, Credential Manager for the token, a privacy page. (L)
12. **Everyday parity.** Date and time in every request, web search, persistent local memory, multilingual replies (Hindi first). (M)

### Stage 3: do it for me (P1, the paid tier)

HeyClicky charges for agent messages, not for talk, so this stage is where credits earn their price.

13. **Dictation and "write it for me".** Hold-to-dictate into any field with a faithful clean-up pass, then screen-aware drafting with memory. (M)
14. **Quick actions with permission.** Open apps and sites, media and volume, Windows settings pages; the Allow once / Always / Not now card answered by voice or click. (M)
15. **Computer use.** Claude computer use driven through UI Automation (no cursor movement where an `Invoke` pattern exists), Escape or mouse movement takes control back. (L)
16. **Background agents.** Cards near the tray with progress, stop, retry and a spoken result. (L)

### Stage 4: knows your stuff (P2)

Whole-document reading, explanation cards with photos, connectors and custom MCP servers, routines, a Home window with chat history and file drops, settings by voice, quiet during calls, voice speed, 3D models, the Chrome extension.

### Stage 5: wait and see (P3)

Named helpers with faces, morning suggestions (paused by HeyClicky in v1.1.1), a skills library (paused in v1.0.49), teams and referrals. Proactive activity watching stays off.

## Where Spooky can beat HeyClicky

1. ~~**Windows first.**~~ Gone: HeyClicky shipped on Windows on Oct 23, 2026. What remains is being the better Windows app: the points below, plus a signed installer and auto-update so it installs as cleanly as theirs.
2. **Hands-free that works on laptop speakers.** HeyClicky has limited always-on mode to headphones since v1.0.31. Spooky cancels its own voice locally with WebRTC AEC3, so it listens and can be interrupted on plain speakers.
3. **"Hey Spooky".** HeyClicky's public pages describe no wake word; it relies on the hotkey and triple-tap. Spooky's shipped: a loose offline check and then the transcript confirming it, so talk that doesn't sound like it never leaves the PC.
4. **Pointing that lands on the real control.** Windows UI Automation gives exact names and edges, and Spooky snaps to them or takes a zoomed second look. The same data can check walkthrough clicks and drive computer use without guessing from pixels.
5. **Drawings that stay on the content.** Scrolling and window moves carry the marks along, and a page change stops an answer that no longer fits. HeyClicky's pages describe nothing similar.
6. **Walkthroughs without a step cap.** HeyClicky stops at 15 steps; the task ledger keeps a 50-step task as cheap per step as a 5-step one and survives a restart.
7. **Local-first privacy you can check.** Echo cancelling, speech detection, UI Automation and scroll tracking run on the PC, nothing leaves until you speak, Spooky's server stores nothing, and memory can be plain files on your own disk. HeyClicky processes everything in the cloud and keeps screenshot analyses.
8. **Teaching for creators.** An optional "show Spooky in recordings" switch lets people record Spooky's drawings for their own tutorials, where HeyClicky spent several releases fixing recordings it broke.
9. **Priced for more of the world.** HeyClicky added rupee pricing with UPI; a Windows app with Hindi replies and UPI checkout reaches the much larger Windows share of that market.

## Top 10 gaps

In build order, the ten gaps that keep Spooky furthest from HeyClicky's level:

1. ~~**Step-by-step walkthroughs** with click detection and the task ledger~~ (done: `core/walkthrough_controller.py`).
2. ~~**Spatial context**: the user draws on the screen to show what they mean~~ (done: `ui/pointer_trail.py`).
3. ~~**Screen memory across the conversation**, including the page just left~~ (done: the previous question's screen, for 10 minutes).
4. ~~**Fast/deep model router and a measured first-word latency**~~ (done: `ai/model_router.py`, `core/response_timing.py`).
5. ~~**Captions and typed questions**~~ (done: `ui/captions_window.py`, `ui/question_composer.py`).
6. ~~**Per-app teaching notes** for the most-used Windows apps~~ (done: `ai/app_teaching_notes.py`).
7. ~~**A hands-on Windows onboarding tour** replacing the Mac video~~ (done: `core/onboarding_tour.py`).
8. **Accounts, usage metering and checkout** so credits can be sold, plus installer and auto-update (P1, L).
9. ~~**Persistent memory, web search and the date**, so it knows the user and the present~~ (done: `ai/user_memory.py`, `WEB_SEARCH_TOOL`).
10. ~~**Doing things**: dictation, quick actions with permission prompts, then computer use and background agents~~ (built: `core/action_center.py`; using the computer is still to be tried on a real desktop).
