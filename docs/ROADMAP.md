# Roadmap: everything HeyClicky does on the Mac, built for Windows

Phase 1, the Windows port of open-source Clicky, is done: Spooky hears you, sees every screen, answers out loud and points at one thing.

The open-source Clicky is only a small part of today's HeyClicky. Everything below comes from the six feature videos on heyclicky.com and its public changelog (v1.0.40 to v1.0.53), checked on 2026-10-22. HeyClicky is Mac-only and closed-source, so each feature is rebuilt here from what it visibly does, not from their code.

**The detailed, up-to-date comparison is [HEYCLICKY_FEATURE_MATCH.md](HEYCLICKY_FEATURE_MATCH.md)** (checked 2026-10-24, covers the whole changelog up to v1.1.1). It goes area by area with HeyClicky's behaviour and release, Spooky's status, effort and priority, and holds the current build order. Where the two documents disagree, follow that one.

## Feature gap

| # | Feature | What it does in HeyClicky | Spooky today |
|---|---------|---------------------------|--------------|
| 1 | Draw on screen, like a teacher at a whiteboard | Explains anything in depth by drawing freely over any app, the way a teacher sketches on a board: free-hand lines and curves, diagrams built up piece by piece, handwritten notes and formulas, underlines and circles, and connectors that link different points into one picture. Not limited to a fixed set of shapes. Each stroke appears while it talks about it. Seen in the videos: proving a² + b² = c² over a Khan Academy video, drawing a walking route between places on a map, marking a measure in sheet music, labelling a 3D app's panels **Done, HeyClicky style** (`ui/drawing_board.py`): drawn straight on the content in one blue ink (lines, curves, arrows, rings, boxes, dashed regions, fading highlights, pill labels), one mark per sentence, each timed to its words, cleared when Spooky stops talking. No board of its own |
| 2 | Step-by-step walkthroughs, any length | Guides you through a whole task in any app (first beat in FL Studio), watching for each click and waiting for the page to load. HeyClicky caps this at 15 steps. Spooky has no cap: instead of carrying every past step in the conversation, it keeps a small task ledger (the goal, a plan of stages, a checklist of finished steps, the current step and what to look for next). Each step sends only that ledger plus a fresh screenshot, so a 50-step task costs the same per step as a 5-step one and the goal is never lost. The ledger is saved to disk, so "continue" works after a pause, a correction or a restart | **Done** (`core/walkthrough_controller.py`): no step cap, the task ledger instead of the conversation, click checks through UI Automation, waits for the screen to settle, saved to disk so "continue" works after a restart |
| 3 | You draw to show it | Hold a shortcut and glide the cursor to draw on the screen yourself ("what is this?"); the drawing goes into the screenshot as context | No |
| 4 | Hands-free mode | Triple-tap ctrl to turn on always-listening conversation, no key to hold. Status shows Listening / Thinking / Speaking | **Done** (`voice/hands_free_listener.py`): triple-tap ctrl or the tray menu; answers only after "hey spooky", heard offline on the PC, so background talk is never sent; say "hey spooky" over Spooky to interrupt it, through speakers too (WebRTC echo cancellation, Spooky ducks while you talk over it, `voice/speaker_output.py`); status pill at the top of the screen; a short spoken acknowledgement while Claude looks |
| 5 | Do things on the PC (computer use) | Opens apps and sites, plays a song in Spotify, changes volume, switches light mode, sets a reminder, opens sites on a chosen monitor. Asks first: Allow once / Always allow / Not now, by voice or click. Never moves your real cursor for background clicks | No (`spooky/actions/` is empty) |
| 6 | Background agents | "Start an agent and go work on it in the background": long tasks run while you keep working, shown as cards in a corner with live progress, stop, retry and voice follow-ups. Says out loud when done | No |
| 7 | Connected apps | Gmail, Calendar, Stripe, Google Ads and more, several accounts per app, plus your own MCP servers by URL or local command | No |
| 8 | Dictation | Hold a shortcut, speak, and clean text is typed into whatever text box you're in (including Electron apps like Slack and VS Code). Double-tap for hands-free dictation. Long recordings are backed up locally | No |
| 9 | Memory | Remembers you across days: how you like it to talk, your work, earlier tasks. Kept as text summaries, deletable | Remembers only the current session |
| 10 | Whole-document reading | Reads the entire PDF, file or web page you ask about, not just what's on screen | Screenshot only |
| 11 | Faster, more natural voice | Real-time voice, warmed-up connection for a fast first reply, fewer filler words, voice speed 0.5x to 1.5x | Speech to text → Claude → ElevenLabs; fixed speed |
| 12 | Model routing | Detailed or screen-heavy questions go to a deeper model automatically | Manual Sonnet / Haiku choice |
| 13 | Several named helpers ("Clickys") | A small team of assistants, each with a name, face, memory, chat history and file folder; made by just describing the job. A Home window to chat, see files and preview documents | One assistant, no chat window |
| 14 | Routines | "Give me a daily briefing", "check this every few hours": scheduled tasks that run while the app is open and catch up once after sleep | No |
| 15 | Suggestions | Proposes concrete tasks from your connected apps and web research; a morning hello with ideas | No |
| 16 | Quiet when busy | Stays silent during calls, screen sharing and Focus / Do Not Disturb | No |
| 17 | Settings by voice | "Talk slower", "stop announcing yourself" walks you to the right setting or remembers it | No |
| 18 | Hands-on onboarding | A two-minute tutorial: say hello, watch it draw, circle something and ask, draft an email reply by voice, try dictation. Plus a short interview so it knows you | Intro video and one prompt |
| 19 | Shortcut choice | Any held combination or a double-tap for each shortcut | Modifier keys only, set in `.env` |
| 20 | Skills | App-specific know-how (Blender, After Effects); currently paused in HeyClicky | No |

Not planned: the Mac notch, teams billing, referrals. Paid plans and usage limits are now planned (subscription credits); see section 16 of [HEYCLICKY_FEATURE_MATCH.md](HEYCLICKY_FEATURE_MATCH.md). Their "proactive agents" (watching your activity unprompted) were removed after privacy complaints, so Spooky won't copy that either.

## Build order

Each phase stands on the one before it.

**Phase 2: teach anything (the core demo).** Features 1, 2, 3, 4, then 11 and 19. Claude returns a drawing script instead of a single `[POINT]` tag: free-form paths (polylines and curves in screenshot pixels), handwritten text, and connectors between named points, each tied to the sentence it belongs to. It is painted stroke by stroke on one click-through full-screen layer per monitor, in step with the speech. Walkthroughs reuse that layer and drive it from the task ledger described in feature 2.

**Phase 3: do it for me.** Features 5, 8, 6 and 16. Claude's computer-use tool plus Windows UI Automation (`uiautomation` / `pywinauto`) to target controls by name, `SendInput` for typing, and a permission prompt before every action. Background agents run that loop on a worker thread and report through cards next to the tray.

**Phase 4: knows you and your apps.** Features 9, 10, 7, 12 and 17. Local memory file under `%LOCALAPPDATA%\SpookyWindows`, document and web-page reading, MCP connectors (Claude's MCP connector support) with per-app accounts.

**Phase 5: a team that works while you're away.** Features 13, 14, 15, 18 and 20. A Home window (Qt) with named helpers, chats and files, routines on a scheduler, suggestions, the hands-on tutorial.

## Other open items

- Windows installer / single-file build (PyInstaller or Nuitka) and auto-update (the original used Sparkle on macOS).
- Replace the onboarding video with a Windows one.
- Optional: show streaming reply text in the bubble (the original hides it too).
