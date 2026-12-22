# What Spooky can do

This guide describes [Spooky 1.3.0 for Windows](https://github.com/tiwarishivam-pixel/spooky-releases/releases/tag/v1.3.0). It includes examples you can try with a harmless document or test profile. Live questions use your Anthropic account and can capture all displays.

## Choosing how to help

Spooky uses the wording of a typed or spoken question and recent context to choose an answer, a lesson, a walkthrough or a requested task. State the goal when a short question could have several meanings. For example, “Explain browser extensions” asks for a lesson. “Show me where to pin this extension” asks for guidance.

| Mode | What happens | How to stay in control |
| --- | --- | --- |
| Direct answer | Spooky speaks and optionally shows captions or marks on the screen. | Ask for a short answer or say “just tell me the steps.” |
| Walkthrough | A stationary pointer, target outline and one instruction appear. After you act, Spooky checks the screen again. | Press **Esc** to pause. Ask to continue, or say “instead, show me…” to change the destination. |
| Lesson | A board shows the working, diagrams and optional 3D parts. | Use the board controls to pause, review, annotate and replay. |
| Desktop task | A separate permission flow allows a bounded task on the foreground desktop. | Check the proposed action. Move the mouse or press **Esc** to interrupt control. |

## Guidance across apps

Ask “Show me how to turn on word wrap in Notepad.” Try moving the window, scrolling or opening a menu. For a different task, try “Show me how to pin an extension to my browser toolbar.” The app uses the visible interface. It requires no browser extension and has no background access to private tabs.

Clicks, scrolling and pressing Enter can lead to a new screenshot and additional charges. Pause before sign-in, payment or other private steps. Do not rely on automatic detection of sensitive content. Small controls, mixed display scaling, fast animations and scrolling panes can cause missed targets. A stationary board stays separate from marks that track window movement.

## Whiteboard and 3D lessons

- **Maths and code.** Try “Solve 2x + 3 = 11 and check the result.” Watch the working, then ask “another example” within 90 seconds. Ask about a loop to connect screen annotations to a sample input.
- **Pen and replay.** Add your own notes, undo a stroke or scrub the timeline. **Replay last lesson** reopens the latest visual steps without a new screenshot or model request. Replay is not a permanent archive of all lessons.
- **Interactive models.** Ask “Show a water molecule in 3D.” Drag or use the arrow keys to rotate. Zoom with the wheel or **+** and **−**. Select oxygen, choose **Isolate**, then **Ask Spooky**. Edit the draft before submitting.
- **Online diagrams.** Explicitly requesting a diagram from the web allows a topic lookup on Wikimedia Commons. A public-domain or CC0 thumbnail may go to Anthropic for this answer. If the lookup fails, Spooky can sketch the subject instead.

Local models include a turbojet, a water molecule and a generic single-board computer. For other subjects the model can describe up to 24 colored solids. The viewer draws them locally. Treat the shapes as approximate illustrations. If model validation fails, the written and spoken lesson can still continue.

## Voice and keyboard

The default speech input uses local multilingual Whisper on the CPU. Hands-free mode uses a separate English wake phrase. **Recheck missed wake phrases locally** can help with missed triggers and uses additional CPU. Available Windows voices affect pronunciation and output language. You can ask in Hindi or Hinglish even if only an English voice is installed.

Hold **Ctrl + Win** to dictate into the active field. Check the field before starting. For ordinary questions, choose Brief, Balanced or Detailed in the tray. Up to two follow-up suggestions can appear for 15 seconds. Selecting one opens an editable draft. **Enter** submits it with a fresh screen, and **Esc** cancels it.

## Tasks, research and history

- Spooky can open apps and settings, change volume and draft text. Some actions require approval. A vague reply should never grant consent. Verify cancellation with a harmless task before working with important data.
- Up to three web research jobs can run concurrently. The app offers progress, cancellation, recovery and local Markdown or CSV output. These jobs do not inherit a signed-in browser session.
- Local memory can hold up to 40 facts and ten recent exchanges. Recent conversation reloads for up to 24 hours. The tray provides recent results and recovery options. See [storage and privacy](ARCHITECTURE.md#stored-data-and-trust-boundaries).
- Direct connected-account access, scheduled routines, background browser automation and a searchable archive of all chats are outside this release.

See [known priorities](ROADMAP.md), [support](../SUPPORT.md) and [release checks](RELEASING.md).
