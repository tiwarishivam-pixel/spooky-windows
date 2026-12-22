# Spooky for Windows

## Source builds after 1.2.0

| Version | What changed | How to verify |
|---|---|---|
| 1.2.1 | Guidance recognises tasks by wording and context across apps, sites and extensions. Explicit destination changes replace a live goal. A target leaving its monitor prompts a fresh check. | Start in an unfamiliar app, then ask “Instead show me how to pin the Notes extension.” Verify the destination on the toolbar. |
| 1.3.0 | The interactive board adds coloured writing, user pen strokes, undo and a visual timeline. A lesson can include an interactive model and highlight its parts during narration. | Ask “Show me a water molecule in 3D.” Rotate it with drag or arrow keys. Zoom with the wheel or + and −. Select oxygen and open a follow-up draft. |
| 1.3.0 | Replay the last visual lesson via the tray or by asking “Replay last lesson.” | Pause and step backward. Confirm the drawing replays without a new screenshot or model call. |

### Scope and limitations

The Windows tests simulate unfamiliar apps, screen changes and browser popups. Real-world results depend on the visible interface and Claude's interpretation. The user operates controls. This guidance does not install a browser extension or control a browser in the background. Never expose passwords, payment details or private codes to screen capture.

Spooky builds approximate 3D schematics. A turbojet, a water molecule and a generic single-board computer are available locally. For other subjects Claude can describe up to 24 coloured solids. The viewer renders locally, selects visible surfaces by depth and never runs generated code. If no valid model arrives, the rest of the board and the spoken explanation remain available. Real product dimensions, anatomical precision and equivalence to another application's renderer are unverified.

The lesson studio keeps the last board in RAM, including any reference thumbnail and local pen notes. It retains no recording or screenshot for replay. Pausing the visual timeline does not pause live speech. Replacing the lesson, forgetting everything, changing the key or quitting clears the studio. Ordinary conversation and screenshot handling still apply to the original question and to any submitted follow-up.

[View a Windows render with sample lesson content](lesson-studio.png)

## Public release 1.2.0

[Released on 22 December 2026](https://github.com/tiwarishivam-pixel/spooky-releases/releases/tag/v1.2.0). The [Windows build](https://github.com/tiwarishivam-pixel/spooky-windows/actions/runs/51002094316) passed 500 tests, a silent install, a local speech runtime check and an upgrade with preferences preserved.

The Instagram walkthrough uses simulated screens in the test suite. Live Instagram navigation still needs a check. Online diagram retrieval can time out or return no suitable public-domain image. In that case, Spooky asks Claude to sketch the diagram.

## Windows comparison for the 1.2.0 public installer, 22 December 2026

This review compares the [source used for the installer](https://github.com/tiwarishivam-pixel/spooky-windows/tree/d3cd4eedb27c550601e3bb45eed89ffc076e2cef) with HeyClicky's [Windows page](https://www.heyclicky.com/for-windows) and [release notes](https://www.heyclicky.com/changelog) through 1.1.7. Some HeyClicky features depend on the plan. The comparison uses public descriptions and excludes Mac-only controls. There is no side-by-side performance benchmark. See the [demo inventory](HEYCLICKY_FEATURE_MATCH.md) for the scenarios behind the comparison.

**Shipped** means the functionality is in the installer. **Partial** means Spooky covers part of the workflow. **Missing** means the named capability is absent. The last column separates missing engineering work from tests on real PCs.

| Workflow | Status | What Spooky 1.2.0 does | Remaining work or validation |
|---|---|---|---|
| Asking a question | Shipped | Double Ctrl for text, push-to-talk, optional “Hey Spooky”, three answer lengths, captions and editable follow-ups. Auto selects a Claude model. | Measure response time on different PCs and check suggestion relevance in real conversations. |
| Choosing how to help | Shipped | Uses wording and recent context to choose a lesson, guidance, a plain answer or an ordinary task. Short follow-ups can inherit the teaching mode for 90 seconds. | Test ambiguous requests across apps and languages. |
| Screen context | Shipped | Captures connected displays, uses the cursor trail and can refer to the preceding screen. Includes 35 sets of teaching notes for apps, sites and tools. | Test small controls on displays with different scaling. Built-in notes do not grant account access. There is no user-created skill library. |
| Whiteboard and 2D teaching | Shipped | Traces common maths symbols and sketches with a pen, reveals longer handwriting-style text and keeps the working visible for review. A live Claude prompt returned the correct steps and check for 2x + 3 = 11. | Verify voice timing during long lessons and legibility on small screens. |
| Guided navigation | Shipped | Shows a stationary pointer, a target outline and one instruction. Checks the screen after clicks, scrolling or Enter. Can correct a wrong turn, pause and resume a saved task. | Verify a live Instagram inbox and a long task interrupted by a restart. The stationary arrow is intentional. |
| Moving content | Partial | Annotations follow movement in the focused window. The board stays fixed. | Track individual panes independently, including horizontal scrolling and dragged content. |
| Online visuals | Partial | Explicit requests can use eligible Wikimedia Commons thumbnails with a sketch fallback. | Improve retrieval reliability and add broader photo cards. |
| Interactive 3D | Missing | Sketches are two-dimensional. | Let people rotate a model and select a part to ask about it. |
| Speech and languages | Partial | Local Whisper transcription, Windows speech, microphone test, optional wake retry and a choice of spoken languages including Hindi and Hinglish. | Localize the English UI, improve voice selection and test quiet speech, false wakes and mixed languages with real speakers. |
| Dictation and drafting | Partial | Ctrl + Win dictates into a text field. Spooky can draft in the foreground app and checks the target. | Support custom vocabulary and safely revise the previous draft in place when the user says “make it shorter”. |
| Quick actions and computer control | Shipped | Opens apps, links and settings, controls media and volume, and can drive the foreground desktop with consent. Mouse movement or Esc returns control. The 10-step loop limit applies to computer control, separate from guided navigation. | Exercise permission expiry, takeover and recovery with real applications. |
| Research and results | Partial | Up to three simultaneous web research jobs, progress cards, cancellation, encrypted recovery and local Markdown or CSV results. | Add longer-running jobs with editable plans, attachments, preview and follow-up messages. |
| Chat and lesson history | Partial | Keeps up to 40 local facts. Reloads up to 10 recent exchanges for 24 hours after the last saved conversation. The tray shows recent files and recovery options. | Add a conversation window, a thread per job, history search, document viewing and drawing replay. |
| Background browser | Missing | Foreground control can operate a visible browser. Web research has no access to private browser sessions. | Add a browser extension with separate task tabs, handoff and permissioned uploads. |
| Connected apps | Missing | Can explain a visible Gmail, Sheets or Drive screen and export local files. | Add direct app access, account selection and permissioned writes. Start with an approved table export to Google Sheets. |
| Routines and proactive work | Missing | Follow-up suggestions respond to the current question. | Add repeat schedules, pause and run history, and optional suggestions based on connected apps with plans to review. |
| First run and controls | Partial | Replayable six-step tour, tray controls, answer settings, keyboard shortcuts and a status overlay. | A single expandable place for conversations, job cards, documents and settings would make ongoing work easier to find. |
| Install and update | Shipped | Windows installer, signed update manifest, checks at startup and every four hours, manual checks, optional idle upgrade and restart. | The EXE lacks a Windows publisher certificate. More visible download and installation progress would help. |

## Product choices

- Spooky uses a personal Anthropic key. There is no Spooky subscription. API usage can cost money. Speech recognition runs locally by default. Questions and screenshots of all monitors go to Anthropic and guidance can send more screenshots.
- The [public release](https://github.com/tiwarishivam-pixel/spooky-releases/releases/tag/v1.2.0) distributes the Windows installer and update manifest. The source repository is private. Public source distribution and macOS support are separate goals.
- HeyClicky advertises connections to over 100 apps on paid plans. HeyClicky's [November release notes](https://www.heyclicky.com/changelog) list 18 interface languages, 117 dictation languages and more than 130 spoken languages. Spooky offers automatic detection and 21 manual language choices for speech recognition. Voice output depends on installed Windows voices.

## Where to close the gap first

These priorities reflect how often the gap can interrupt an ordinary task. They are engineering recommendations, not a measured parity score.

1. **Keep the pointer on the right thing.** In a split editor, mark a line, scroll the file tree, then scroll the editor. The mark should move only with its own pane. Repeat on a second display at 150% scale. This matters on every screen explanation.
2. **Let users return to a job.** Ask for a comparison, close the panel, reopen it tomorrow and ask to add one more row. The new request should use only the selected job and save a new result. Start with a searchable local history and progress view.
3. **Revise an existing draft.** Ask Spooky to shorten the reply it just inserted. Verify the same field and unchanged text before replacing anything. If the user edits the field or switches apps, offer an editable copy.
4. **Connect research to the destination.** Export a previewed table to a user-selected Google Sheet with explicit consent. Keep local CSV available. Add schedules after users can see each job's status, cancel it and avoid duplicate writes.
5. **Enrich explanations.** Try a labeled interactive model with rotation, keyboard navigation and a 2D fallback. Measure this separately from ordinary screen targeting.

## Try this build

1. Set your own Anthropic key, tap Ctrl twice and ask about a short piece of code. Change answer length and ask again.
2. If a follow-up appears, choose it, edit it and press Esc. Confirm nothing was sent. Repeat with Enter and verify that the new answer uses the current screen.
3. Disable suggestions, switch windows and interrupt playback. Confirm that old suggestions stay dismissed.
4. Ask for guidance one step at a time. Try “रुक जाओ” and “aage badho”. A phrase such as “stop मत करो” must never count as a local stop command.
5. On a harmless permission card, try “yes, but wait”. It must never grant permission. An unrelated question should leave the card available.

For installation, upgrade and signing checks see the [release guide](RELEASING.md).


## Trying a visual lesson

- Ask “Teach me how to solve 2x + 3 = 11.” The pen traces the working in time with the explanation. Ask “Another example” within 90 seconds to continue.
- Try “Visualize a queue.” A board diagram uses its own coordinates so it stays put as you scroll.
- “Fetch an online diagram of the water cycle” permits a Wikimedia Commons lookup of the named topic. The app can send a public-domain thumbnail to Claude for this turn. If no suitable image loads, Claude is asked to draw instead. An ordinary lesson makes no Commons request.
- Try “I can’t find my message requests on Instagram.” Follow the static pointer and the instruction above the app. You operate the controls. Guided steps can send fresh screenshots of all monitors to Anthropic and incur API costs. Press Esc before opening private information. Say “continue” to resume.
