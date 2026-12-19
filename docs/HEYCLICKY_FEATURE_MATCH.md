# HeyClicky demos and Spooky for Windows

Review date 19 December 2026. The goal is a Windows companion people can use with their own Anthropic key. This comparison supersedes the October assessment. See the [roadmap](ROADMAP.md) and [release procedure](RELEASING.md).

## What to work on first

1. **First question and voice quality.** A clean install must reach a useful typed answer with one key. Then check soft Hindi, Hinglish and Indian English on real laptop microphones. A missed wake phrase, a bad transcript and an answer in the wrong language are different failures.
2. **Teaching on screen.** Replay FL Studio, anatomy and a guided task. Spooky already has a cursor trail, pointing, 2D drawings, follow-up questions and a resumable walkthrough. Verify exact targets and timing in moving windows before calling the demos matched.
3. **Doing the work.** A research job can produce a local table. The public demo ends inside Google Sheets. The remaining work includes permissions, background browser control, task history, follow-up conversations, progress and export.
4. **Richer explanations.** Add interactive models, real image references, editable plans and optional suggestions. Provide accessible keyboard navigation and a clear way to dismiss each overlay.

## Review coverage

The [homepage](https://www.heyclicky.com/) and [changelog](https://www.heyclicky.com/changelog) are the source index. The inventory separates ten homepage placements from 30 release clips. Some repeat material. Background animations and decorations are excluded.

- **Preview** means an embedded preview, thumbnail or selected frames. **Post + frames** includes the original X post and a sample from its player or the embedded preview. Several samples show only an opening frame or a presenter.
- **Transcript + preview** uses the visible YouTube transcript along with the release preview. Automatic captions may mishear names. **Frames** is a visual sample from a clip without a transcript.
- All 20 X posts and five YouTube pages linked from the changelog were opened. This is a sampling and transcript review. Full uninterrupted playback of every video and audio track has not been verified. Feature descriptions also draw on the surrounding release notes. A team recap alone cannot establish a feature or a performance number.
- Spooky observations are based on this source tree and offline checks. End-to-end trials on a clean Windows install are outstanding. No percentages of feature parity are estimated from edited videos.

## Homepage inventory

| Placement | Evidence | Spooky scenario |
|---|---|---|
| hello.mov | Intro preview with a Linux setup page and a Raspberry Pi | Ask for the very next setup step on a busy page. Change tabs and confirm stale marks clear. |
| heyclicky-draw.mov | Blackboard and sketch in the opening | Draw a short explanation in empty space without covering source content. |
| usecase.mov | Presenter introduction sampled | Follow up about the current screen without restating the full question. Specific later steps are unverified. |
| it-draws-too-omg.mov | Vertical presenter and drawn diagram | Keep multi-part annotations legible in small windows. |
| daddyshome.mov | Seated user facing several displays | Test the wake phrase across a desk and identify the correct monitor. |
| nohandstricklol.mov | Developer desktop in the opening | Check hands-free use while an editor is in focus. Interruptions need a separate live test. |
| clicky-fl.mp4 | Shortcut followed by an arrow toward Track 1 in FL Studio | Start from an empty project. Identify the track, then guide the user to the next beat. |
| clicky-spatial.mp4 | A selected muscle is identified as pectoralis major | Circle one region near several similar objects. Require the answer and label to refer to that region. |
| clicky-agent.mp4 | Creator research, progress UI, then a multi-row Google Sheet in Chrome | Request ten creators with source URLs. Validate all rows, duplicate handling and file reopening. Sheets remains a gap. |
| Additional demo button, fb-thumb.mp4 | Button and thumbnail identified. Full destination playback unverified | Check for additional scenarios before treating this as a separate demo. |

## Release clips in site order

The five inline entries link to the changelog. The other entries link directly to their original posts or videos. Product behavior on macOS can differ from Windows.

| # | Clip | Evidence | Observation or related release note | Spooky status and next test |
|---|---|---|---|---|
| 1 | [Mac 1.1.7](https://www.heyclicky.com/changelog) | Preview | Suggestion cards in preview. Notes cover editable plans, time estimates and drawings following a pane. | Existing scroll tracking works at window level. Test split panes. Add opt-in planning, pause, edit and dismiss. |
| 2 | [1.1.4](https://www.heyclicky.com/changelog) | Preview | Language screens. Notes distinguish UI, speech and dictation. | English UI. Test automatic language choice and missing voice handling independently of UI translation. |
| 3 | [1.1.3](https://www.heyclicky.com/changelog) | Preview | Summary and long-running work. Notes cover answer preferences. | Brief, Balanced and Detailed are selectable. Suggested questions can be edited before submission. Test relevance and long-task summaries. |
| 4 | [Everything we shipped](https://x.com/heyclicky/status/2117799017526813012) | Post + frames | Team recap opening. Release covers multilingual use and agent chat. | Test a follow-up that refers to a completed job by name without rereading unrelated files. |
| 5 | [Draw 3D](https://www.youtube.com/watch?v=xOkfw1_ePhg) | Transcript + preview | Jet cutaway in preview. Livestream transcript covers Raspberry Pi parts, diagrams, desktop control and browser tasks. | 2D only. Add rotatable labeled parts, camera reset, and selected-part questions. See timestamps below. |
| 6 | [Notch peek](https://www.heyclicky.com/changelog) | Preview | Hover entry point to suggestions and recent activity. | Four recent result links in the tray. Add a keyboard-accessible status preview for running jobs. |
| 7 | [Home resize](https://www.heyclicky.com/changelog) | Preview | Resizable task and conversation view. | Scrollable tray settings exist. A resizable activity view with search and follow-up is missing. |
| 8 | [Clickys](https://www.youtube.com/watch?v=Bo5v6QxsLnw) | Frames | Avatar picker visible around 0:18. | Voice and model settings exist. Keep an original visual design. Consider per-profile instructions and voices. |
| 9 | [Walkthroughs](https://x.com/heyclicky/status/2092056679294853622) | Post + frames | Short team film. Release describes long guided tasks. | Step ledger, click checks and resume exist. Test a 20-step task, wrong turns and a restart. |
| 10 | [July recap](https://x.com/heyclicky/status/2080392465018941624) | Post + frames | Weekly team update. | Recheck the core demos after each voice or overlay change. No additional user workflow inferred from the opening. |
| 11 | [New home](https://x.com/heyclicky/status/2078900955589050711) | Post + frames | Product page and shortcut demonstration. | Keep download, key setup, costs and the first keyboard shortcut together. Verify a clean first run. |
| 12 | [Dictation](https://www.youtube.com/watch?v=km54y7Xd_7g) | Transcript + preview | Transcript covers dictation, Gmail replies, code instructions and slide text. | Separate literal dictation from screen-aware drafting. Preserve the active field and never send on the user’s behalf. Add follow-up editing. |
| 13 | [Spatial context](https://www.youtube.com/watch?v=bLnkvjw7j84) | Transcript + preview | Anatomy selection and a website edit aimed at the circled region. | Cursor trail informs the first answer. Preserve the selected region through an approved action and revalidate after layout changes. |
| 14 | [Fable demo](https://x.com/heyclicky/status/2072514248220225885?s=20) | Post + frames | Model announcement. | Keep Auto, Haiku and Sonnet. Verify availability for each user’s API account. Compare task success, latency and cost. |
| 15 | [Revenue milestone](https://x.com/heyclicky/status/2070992648870178935) | Post + frames | Team celebration. | No engineering requirement. |
| 16 | [Demo day](https://x.com/heyclicky/status/2068516733812658476) | Post + frames | Event footage. Adjacent release describes app-specific guides. | Expand teaching notes from real failures. Prioritize creative tools, browsers and editors. |
| 17 | [Draw on screen](https://www.youtube.com/watch?v=nT16HPxYX-s) | Transcript + preview | Transcript includes a geometric proof and FL Studio step sequencer. | Check timing, shape accuracy and continuity between spoken phrases. Local SAPI estimates alignment. |
| 18 | [Realtime computer use](https://x.com/FarzaTV/status/2060865350036750847?s=20) | Post + frames | Developer desktop, editor and terminal. Post describes voice control. | Approved controller and stop controls exist. Measure command-to-action time, safe cancellation and recovery on focus changes. |
| 19 | [June 9 shipping update](https://x.com/heyclicky/status/2064493410116112633) | Post + frames | Team recap. Notes include keyboard and freeze fixes. | Stress-test simultaneous shortcuts, repeated cancellation and slow network responses. |
| 20 | [Daddy’s home](https://x.com/heyclicky/status/2061650962004218327) | Post + frames | Multiple screens, headphones and hands-free use. | Wake phrase required. Test quiet speakers, interruptions and echo using a laptop and headphones separately. |
| 21 | [Notch teaser](https://x.com/FarzaTV/status/2054397864009408889) | Post + frames | Desktop teaser. | Make ongoing work easy to reopen from the Windows tray. No need for a Mac-style notch. |
| 22 | [Notch agents](https://x.com/FarzaTV/status/2055774393243230387?s=20) | Post + frames | Post describes proactive assistance. | Opt-in suggestions need a clear explanation of the input they use, a dismissal and an off switch. |
| 23 | [Agents week](https://x.com/heyclicky/status/2053236917664436580) | Post + frames | Team update on agents and skills. | Reusable instruction templates and skill selection are missing. Keep approvals per task. |
| 24 | [Computer use](https://x.com/FarzaTV/status/2051454940326097220?s=20) | Post + frames | Post covers visible clicks, saved ideas and Google apps. | Foreground control is bounded. No direct Gmail, Calendar or Drive connectors. |
| 25 | [Late night](https://x.com/heyclicky/status/2050667556705595579) | Post + frames | Team film. Release describes spoken agent follow-ups. | For ambiguous tasks, ask for a missing detail before starting. Persist the decision with the job. |
| 26 | [Being fixed](https://x.com/heyclicky/status/2048940512095420431) | Post + frames | Team clip and release on freezes and quitting. | Quit during speech, recording and research. Verify the microphone and keyboard hooks are released. |
| 27 | [Agents demo](https://x.com/FarzaTV/status/2048203459976188261?s=20) | Post + frames | Desktop pointer. Post describes launching research and native app jobs. | Web research can save a local CSV or Markdown file. A background browser and connected app actions are missing. |
| 28 | [Next teaser](https://x.com/FarzaTV/status/2047026688970850385) | Post + frames | Pointer beside the cursor. | Check visibility at high DPI, hit testing and idle CPU use. |
| 29 | [Got shipped](https://x.com/heyclicky/status/2048222801434398858) | Post + frames | Team update. | Exercise quit, relaunch and task recovery. No separate product requirement from the recap. |
| 30 | [First demo](https://x.com/FarzaTV/status/2041314633978659092?s=20) | Post + frames | Cursor over Xcode and DaVinci Resolve. | Test pointing at a nonstandard control and teaching a beginner without obscuring the timeline. |

## Useful places to replay

| Source | Behavior to check |
|---|---|
| [Drawing, 0:18](https://www.youtube.com/watch?v=nT16HPxYX-s&t=18s) and [1:33](https://www.youtube.com/watch?v=nT16HPxYX-s&t=93s) | Draw squares on the sides of a triangle. In a sequencer, indicate positions 1, 5, 9 and 13 in order. |
| [Spatial context, 0:17](https://www.youtube.com/watch?v=bLnkvjw7j84&t=17s) and [0:47](https://www.youtube.com/watch?v=bLnkvjw7j84&t=47s) | Ask about a selected area. Carry the selection into a follow-up edit. |
| [Dictation, 0:47](https://www.youtube.com/watch?v=km54y7Xd_7g&t=47s) and [1:33](https://www.youtube.com/watch?v=km54y7Xd_7g&t=93s) | Draft in the focused email field, then try a slide opener. Check target changes and whether Enter is ever pressed. |
| [Launch stream, 11:18](https://www.youtube.com/watch?v=xOkfw1_ePhg&t=678s) and [14:00](https://www.youtube.com/watch?v=xOkfw1_ePhg&t=840s) | Use context for writing and ask by voice about the status of a past job. |
| [29:51](https://www.youtube.com/watch?v=xOkfw1_ePhg&t=1791s), [32:06](https://www.youtube.com/watch?v=xOkfw1_ePhg&t=1926s) and [37:18](https://www.youtube.com/watch?v=xOkfw1_ePhg&t=2238s) | Show a jet cutaway, Raspberry Pi components and a biological process. Test spatial relationships, labels and follow-ups. |
| [46:30](https://www.youtube.com/watch?v=xOkfw1_ePhg&t=2790s) and [53:09](https://www.youtube.com/watch?v=xOkfw1_ePhg&t=3189s) | Work on a copy during a visible desktop edit. Separately test an isolated background browser job. |
| [1:01:20](https://www.youtube.com/watch?v=xOkfw1_ePhg&t=3680s), [1:05:47](https://www.youtube.com/watch?v=xOkfw1_ePhg&t=3947s) and [1:12:02](https://www.youtube.com/watch?v=xOkfw1_ePhg&t=4322s) | Return to a previous agent, configure a recurring task and explain an engine on Windows. |

## Proposed release targets

These thresholds are engineering goals. They have not yet been measured against a live API, a real microphone or the commercial application.

| Test | How to measure | Target |
|---|---|---|
| Fresh install | Windows 10 and 11, empty user profile, then an upgrade. Try a bad key, replace it, remove it and restart. | No credentials in the bundle or logs. Typed question works with only the user’s verified key. No model download before user action. |
| Wake detection | At least five speakers per language group, 20 attempts per speaker at normal and soft levels. Use the same distance, then repeat with fan noise. Compare local recheck on and off. | At least 95% detected at ordinary volume and 90% at soft volume per group. Report confidence and misses by device. |
| False wakes | Eight hours of conversation, TV, silence and Spooky’s own speech. Include similar phrases without a real request. | Zero unintended screen requests in the test. Measure CPU cost of local rechecks separately. |
| Language | Hindi, Hinglish, Indian English and another regional language. Ask the same ten questions using push-to-talk and hands-free. | Preserve the intended task, names and numbers in at least 90% of turns and match reply language in at least 95%. Record wrong-script, wrong-voice and missing-voice cases separately. |
| Response time | From release of the hotkey or end of speech to the first useful caption and first useful audio, logged separately. Use 50 ordinary screen questions per PC. | Warm median at most 3.5 s and 95th percentile at most 6 s. Report cold model load, speech recognition, network and voice time separately. Exclude chimes and acknowledgements. |
| Pointing | 50 controls across two monitors at 100%, 125% and 150% scaling. Scroll one pane, then move the window. | At least 45 first tips inside the intended control. No misplaced clicks after switching tabs or displays. |
| Research and safety | Ten-row sourced CSV, two concurrent jobs with the same title, a cancelled request and a resumed request. Test stale permissions and manual takeover. | Both files reopen correctly. No formula execution, silent overwrites or action after cancellation. Report unsupported connectors distinctly. |

## Voice coverage and privacy

The [November releases](https://www.heyclicky.com/changelog) describe 18 interface languages, speech in 133 languages and dictation in 117. These are different vendor claims. A language appearing in a model picker does not establish recognition quality.

Spooky uses multilingual Whisper locally after the speech pack is installed. Vosk still listens for an English wake phrase. The optional local recheck costs CPU. Windows speaks through matching installed voices and falls back to captions. Some short status messages and the interface remain English. A user’s questions and monitor images are sent to Anthropic. Web tasks and follow-ups can generate additional API charges. See [data and control](../README.md#data-and-control).
