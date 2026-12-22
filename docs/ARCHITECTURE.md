# Spooky for Windows architecture

Spooky runs in a single Windows user session. The tray app owns the microphone, screen capture, local files, keyboard hooks and desktop controls. The user supplies the Anthropic credential. The static download site has no role in inference.

## A question through the system

```mermaid
flowchart TD
  Tray[Tray panel and global shortcuts] --> State[CompanionManager on Qt main thread]
  Mic[Microphone] --> Audio[Conditioning and optional echo cancellation]
  Audio --> PTT[Hold Ctrl + Alt]
  Audio --> Wake[Hands-free detector and wake check]
  PTT --> Local[Local Whisper]
  Wake --> Local
  Local --> State
  Audio --> Test[Five-second local mic test]
  Test --> Preview[Panel transcript only]
  State --> Capture[Capture monitors and cursor trail]
  State --> History[Local facts, recent turns and matching app notes]
  Capture --> Input[Model selection and request context]
  History --> Input
  Input --> API[Anthropic API]
  API --> Stream[Streaming text, speech segments and action tags]
  Stream --> Voice[Windows voices or captions]
  Stream --> Visual[Pointer, drawings and guided steps]
  Stream --> Lesson[Validated lesson data]
  Lesson --> Board[Whiteboard and local 3D viewer]
  Stream --> Actions[Local action controller]
  Actions --> Desktop[Approved foreground task]
  Actions --> Research[Background web tools]
  Research --> Results[Markdown or CSV]
  Desktop --> Recovery[Encrypted checkpoints]
  Research --> Recovery
```

### Runtime boundaries

- [Entry point](../spooky/__main__.py) creates the Qt application, enforces one running copy and sets up the tray. A packaged build uses public settings and ignores developer API keys. [Key setup](../spooky/core/api_key.py) checks the model list before atomically replacing a Windows DPAPI-protected key. A valid key can still lack model permission or API balance.
- [CompanionManager](../spooky/core/companion_manager.py) coordinates idle, listening, processing and speaking. Worker threads hand UI work back through [MainThreadInvoker](../spooky/core/main_thread_invoker.py). Screen capture must run on the GUI thread. Speech playback, network requests and hooks have independent lifetimes. Cancellation checks keep stale callbacks from painting the next response.
- [Audio capture](../spooky/voice/microphone_capture.py) produces mono 16 kHz PCM16 in 50 ms chunks. Raw WASAPI conditioning handles channel imbalance and rumble. A selected microphone can fall back to the default. The optional [echo canceller](../spooky/voice/echo_canceller.py) uses the app's playback reference. Interrupting through laptop speakers depends on that setting and the acoustic environment.
- [Hands-free](../spooky/voice/hands_free_listener.py) uses adaptive voice detection, buffered audio, an offline English wake model and transcript confirmation. An optional local recheck can recover short missed phrases. It uses extra CPU. The five-second microphone test bypasses the question and screen pipeline.
- [Local transcription](../spooky/voice/transcription/local_whisper_provider.py) runs multilingual Whisper small on the CPU with int8 inference. Loading can start early. Recognition collects the turn before decoding. Model setup is an explicit download. [Windows speech](../spooky/voice/local_speech.py) chooses an installed voice, or estimates reading time for captions. Local word timing is approximate. Source builds also expose optional hosted speech adapters.
- [Model routing](../spooky/ai/model_router.py) uses explicit model selection or local heuristics. Many cues are English. The [Claude client](../spooky/ai/claude_vision_client.py) streams text, requests caching of the stable prompt, and offers limited web search outside walkthrough steps. The system uses the user's API budget. There is no project API proxy.
- [Capture](../spooky/screen/screen_capture.py) generates a JPEG per display, downscaled to a 1,280 pixel long edge. The cursor trail is composited into the question image. [Pointing refinement](../spooky/ai/pointing_refiner.py) tries Windows UI Automation and can request a second look at a crop. Each monitor's screenshot maps into Qt logical coordinates with a top-left origin. [Screen change detection](../spooky/screen/screen_change_watcher.py) uses local grayscale samples and phase correlation to estimate scrolling. A change of page can invalidate the explanation.
- [Drawing plans](../spooky/ui/drawing_planner.py) time the marks relative to speech. A small overlay places the pointer immediately at its target. Blue marks follow the content. Numbered whiteboard lines appear with speech and remain anchored to one side for review. Separate click-through drawing surfaces span each display. Windows display affinity excludes these windows from ordinary screen capture on supported builds.
- [Walkthroughs](../spooky/core/walkthrough_controller.py) compare the next click with the target, watch for page changes, wait for the screen to settle and request a new step with a ledger. The user performs each step. [Local intent hints](../spooky/ai/teaching_intent.py) distinguish learning from navigation. During guidance, action and writing tags are inert. Esc pauses further requests. A request for a private sign-in pauses the session when the model emits a pause record. A [desktop task](../spooky/core/computer_use_session.py) instead asks permission to act, then runs a bounded loop on the real desktop with takeover checks. The restrictions on sending, payment and credentials are partly model instructions. They are not OS isolation.
- [ActionCenter](../spooky/core/action_center.py) manages consent, progress, cancellation and recovery. [Research jobs](../spooky/core/background_agents.py) can use provider web tools. They have no general access to the user's desktop, private browser tabs or documents. Local code saves results. Three jobs can run concurrently. Each run permits six iterations before offering continuation.

### Visual lessons

[Teaching intent](../spooky/ai/teaching_intent.py) distinguishes an explanation from a request to locate a control. [Lesson models](../spooky/ai/lesson_model.py) limit the shapes the app can display. The [lesson studio](../spooky/ui/lesson_studio.py) coordinates the [board](../spooky/ui/lesson_board.py), timing, selection and replay. The [3D view](../spooky/ui/model_view.py) uses a [local renderer](../spooky/ui/solid_render.py) for projection, lighting and depth tests.

The model supplies data only. Keep geometry bounded and reject invalid input before drawing. A selection may open an editable question. Only submission starts a new question. Release rendering workers and native controls before Qt teardown. See the [lesson tests](../tests/test_lesson_studio.py).

## Stored data and trust boundaries

| Data | Storage or destination | User control and limitations |
|---|---|---|
| Personal API key | DPAPI-protected `anthropic.key` under the user's local app data | Replace or remove in the tray. Removal does not revoke the provider credential. |
| Microphone audio | Local buffers in the default build | Whisper transcribes on the PC. Optional source-only cloud adapters have separate data flows. |
| Ordinary questions | Anthropic receives text, selected context and screenshots of all monitors | Close sensitive content before asking. A cheap model selection alone does not remove images. |
| Previous screen | Most recent exchange in memory | May accompany follow-ups for up to ten minutes. Regular saved conversation history contains text only. |
| Preferences, facts and conversation | Readable files under `%LOCALAPPDATA%\SpookyWindows` | Up to 40 facts and ten recent exchanges. Conversation reload is limited to 24 hours. Relevant content can accompany later requests. |
| Walkthrough and task state | A local walkthrough ledger plus separate DPAPI-protected task checkpoints | A checkpoint can contain images. Resume can resend saved context. Discard is available for saved jobs. |
| Research output | Markdown and CSV files under `Documents\Spooky` | Four recent links appear in the panel. Files remain on disk independently of chat memory. |
| Diagnostic events | Local logs by default | Optional analytics only for configured source builds. Avoid storing keys, raw dictation or screenshots in logs. |

The memory button clears remembered facts and conversation history. It does not clear every file in the table. Treat uninstall, credential removal, clearing memory and deleting results as separate operations.

## Design risks and next changes

1. **Speech latency and language.** Measure the stages separately. Investigate incremental local decoding and a warm CPU budget before changing the model. Localize intent matching, permission prompts and stop commands, with tests for negation and code-switching.
2. **Screen scope.** Add user-selectable display or window capture and a text-only mode. Verify scope invariants for crops, previous screens, recovery and tool follow-ups.
3. **Separation of responsibilities.** Extract audio-session ownership and question orchestration from the Qt manager. Bind every input, recording, response, overlay and permission card to an explicit session identity. Test replacement, cancellation and late callbacks.
4. **Reliable work.** Build a durable local task store with job IDs, event history, user handoff, separate approval state and retry rules that cannot repeat side effects. Establish the boundary between read-only research and browser writes before adding connectors or routines.
5. **Visuals.** Anchor each mark to the correct scrolling pane. Keep interactive diagrams in a separate renderer with bounded input, keyboard navigation and a 2D fallback.
6. **Distribution.** Exercise [installer checks](../.github/workflows/windows-installer.yml), signing, upgrade, rollback and uninstallation on clean Windows machines. The [feature inventory](CAPABILITIES.md) defines the remaining acceptance tests.
