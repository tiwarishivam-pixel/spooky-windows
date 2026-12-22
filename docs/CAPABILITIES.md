# Spooky for Windows 1.2.0

[Released on 22 December 2026](https://github.com/tiwarishivam-pixel/spooky-releases/releases/tag/v1.2.0). The [Windows build](https://github.com/tiwarishivam-pixel/spooky-windows/actions/runs/51002094316) passed 500 tests, a silent install, a local speech runtime check and an upgrade with preferences preserved.

The Instagram walkthrough uses simulated screens in the test suite. Live Instagram navigation still needs a check. Online diagram retrieval can time out or return no suitable public-domain image. In that case, Spooky asks Claude to sketch the diagram.

This comparison covers the Windows source and the [published HeyClicky features](https://www.heyclicky.com/changelog) reviewed on 19 December 2026. The [demo inventory and acceptance tests](HEYCLICKY_FEATURE_MATCH.md) describe what still needs live validation. An implemented workflow does not establish matching speed or accuracy.

| Workflow | HeyClicky describes | Spooky implements | Remaining checks or gaps |
|---|---|---|---|
| Asking a question | Voice, typed chat and suggested next questions | Double Ctrl, push-to-talk, optional wake detection and editable suggestions. Three answer lengths. | Check the relevance of suggestions in real conversations. No proactive connected-app suggestions. |
| Screen teaching | Points and draws on content as individual panes move | Cursor trails, UI Automation targeting, zoomed checks, stationary pointing, 2D annotations, timed pen writing, sketches and optional Commons diagrams and window-level scroll tracking | Split panes, independent horizontal scroll and mixed-DPI accuracy need tests. Interactive 3D is absent. |
| Walkthroughs | Multi-step guidance | Natural-language app guidance, a step ledger, visible instructions for typing, Enter and scrolling, scroll-aware click checks, wrong-target nudges, Esc to pause and resume after restart | Run a long guided task in an editor, interrupt it, restart and verify the target and next step. |
| Speech and dictation | Multilingual speech, dictation and interface | Local Whisper, Windows voices, captions, five-second microphone test and local wake retry | English interface. Check quiet speech, false wakes and code-switching with actual speakers. |
| Writing | Drafting and later edits in the same field | Dictation and writing into the foreground app with target checks | Follow-up replacement of an earlier draft needs reliable field and range validation. |
| Research | Background jobs and connected apps | Web research, progress cards, encrypted recovery and local CSV or Markdown results | No direct Sheets upload, connected accounts, searchable job conversations or recurring jobs. |
| Desktop actions | Foreground computer control | Per-task consent, manual takeover, step and screenshot limits | Recheck cancellation and permission expiry with real Windows applications. |
| Returning to work | A Windows chat view and separate conversations for agent jobs | Ten recent exchanges reloaded for up to 24 hours, up to 40 local facts, four recent result links and task checkpoints | No searchable conversation view or dedicated chat for each job. |
| Installation and updates | In-app installer progress and automatic updates on supported Windows versions | A per-user installer, a packaged runtime check and manual upgrades | The installer is unsigned unless built with signing credentials. No in-app update path. |

## Where to close the gap first

These priorities reflect how often the gap can interrupt an ordinary task. They are engineering recommendations, not a measured parity score.

1. **Keep the pointer on the right thing.** In a split editor, mark a line, scroll the file tree, then scroll the editor. The mark should move only with its own pane. Repeat on a second display at 150% scale. This matters on every screen explanation.
2. **Let users return to a job.** Ask for a comparison, close the panel, reopen it tomorrow and ask to add one more row. The new request should use only the selected job and save a new result. Start with a searchable local history and progress view.
3. **Revise an existing draft.** Ask Spooky to shorten the reply it just inserted. Verify the same field and unchanged text before replacing anything. If the user edits the field or switches apps, offer an editable copy.
4. **Connect research to the destination.** Export a previewed table to a user-selected Google Sheet with explicit consent. Keep local CSV available. Add schedules after users can see each job's status, cancel it and avoid duplicate writes.
5. **Enrich explanations.** Try a labeled interactive model with rotation, keyboard navigation and a 2D fallback. Measure this separately from ordinary screen targeting.

The [Windows introduction and subsequent release notes](https://www.heyclicky.com/changelog) describe a browser extension, interactive models and chat. Some later improvements are marked Mac only. The comparison excludes Mac-only controls. The [product page](https://www.heyclicky.com/) describes connections and routines by plan. No live benchmark of the two products has been run.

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
