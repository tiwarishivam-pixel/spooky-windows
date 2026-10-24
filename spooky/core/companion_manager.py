"""
Central state machine. Port of CompanionManager.swift.

Owns the whole push-to-talk pipeline:
  hotkey down -> microphone + streaming speech-to-text
  hotkey up   -> final transcript -> screenshots of every monitor -> Claude
              -> speak the reply with ElevenLabs -> fly to [POINT:x,y] if given

and hands-free mode (HeyClicky's always-on mode, ctrl tapped three times):
  the echo-cancelled microphone stays open; when the user starts talking a
  turn begins (interrupting Spooky if it is talking), and when they finish
  the same pipeline runs. A short spoken acknowledgement fills the wait.

and the first-run onboarding:
  Start -> music -> "hey! i'm spooky" -> intro video -> at 40 s Spooky points
  at something on screen -> video ends -> "press ctrl + alt and introduce yourself"

Threading: this object lives on the Qt main thread. Callbacks from the hotkey
hook, microphone, websocket and response pipeline arrive on other threads and
are marshalled back here with MainThreadInvoker before touching any UI.
"""

import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Callable

import httpx
from PySide6.QtCore import QObject, QPointF, QTimer, Signal

from spooky.ai.claude_vision_client import (
    REQUEST_KIND_ONBOARDING_DEMO,
    ClaudeResponseCancelled,
    ClaudeVisionClient,
    ConversationExchange,
    LabeledImage,
)
from spooky.ai.companion_prompts import (
    COMPANION_VOICE_RESPONSE_SYSTEM_PROMPT,
    ONBOARDING_DEMO_SYSTEM_PROMPT,
    ONBOARDING_DEMO_USER_PROMPT,
    TRANSCRIPTION_KEYTERMS,
)
from spooky.ai.drawing_script_parser import parse_drawing_script
from spooky.ai.point_tag_parser import PointingParseResult, map_screenshot_point_to_screen_point, parse_pointing_tag
from spooky.ai.pointing_refiner import refine_pointing_target
from spooky.ai.speech_segmenter import SpeechSegmenter
from spooky.core.analytics import SpookyAnalytics
from spooky.core.app_configuration import AppConfiguration, UserPreferences
from spooky.core.main_thread_invoker import MainThreadInvoker
from spooky.core.spooky_account import (
    OutOfQuestionsError,
    SignInRequiredError,
    SpookyAccount,
    SpookyAccountError,
    WorkerRateLimitedError,
)
from spooky.core.windows_permissions import has_microphone_permission
from spooky.screen.screen_capture import ScreenCapture, capture_all_screens_as_jpeg
from spooky.ui.buddy_overlay_window import BuddyOverlayWindow, CompanionVoiceState
from spooky.screen.screen_change_watcher import ScreenChangeWatcher
from spooky.ui.drawing_board import DrawingBoard
from spooky.ui.drawing_planner import DrawingPlanSession, PlannedDrawing, move_planned_drawing
from spooky.ui.onboarding_media import OnboardingMusicPlayer, OnboardingVideoWindow
from spooky.ui.voice_status_pill import VoiceStatusPill
from spooky.ui.window_layering import TopLayerKeeper
from spooky.voice.echo_canceller import EchoCanceller
from spooky.voice.elevenlabs_tts_client import ElevenLabsTTSClient, SpeechTiming, StreamingSpeech
from spooky.voice.hands_free_listener import HandsFreeListener
from spooky.voice.microphone_capture import MICROPHONE_SAMPLE_RATE, MicrophoneCapture, MicrophoneUnavailableError
from spooky.voice.playback_reference import PlaybackReference
from spooky.voice.push_to_talk_shortcut_monitor import PushToTalkShortcutMonitor, ShortcutTransition
from spooky.voice.spoken_acknowledgements import SpokenAcknowledgements
from spooky.voice.system_speech_fallback import speak_with_windows_system_voice
from spooky.voice.transcription.transcription_provider import (
    StreamingTranscriptionSession,
    create_transcription_provider,
)

logger = logging.getLogger(__name__)

MAXIMUM_CONVERSATION_HISTORY_EXCHANGES = 10
ERROR_FALLBACK_UTTERANCE = "sorry, i couldn't reach my brain. check the spooky log for what went wrong."
# Said when the user moves to another page while Spooky explains the old one.
SCREEN_CHANGED_UTTERANCE = "looks like the screen changed, so i stopped. ask me again about what's there now."
SCREEN_CHANGED_BUBBLE_TEXT = "screen changed, ask me again"
# Proxy mode: said instead of the generic error when the worker turns a question down.
OUT_OF_QUESTIONS_UTTERANCE = (
    "you've used all your free questions for this month. click my icon in the tray to upgrade to pro."
)
OUT_OF_QUESTIONS_BUBBLE_TEXT = "out of free questions"
SIGN_IN_NEEDED_UTTERANCE = "you'll need to sign in first. i opened the spooky panel for you."
RATE_LIMITED_UTTERANCE = "you're asking faster than i can keep up. give me a minute and try again."
# If the answer hasn't started this long after the question, Spooky says "okay, one sec" first.
ACKNOWLEDGEMENT_DELAY_SECONDS = 0.9
# Spooky's voice keeps echoing round the room briefly after playback stops.
ECHO_TAIL_SECONDS = 0.35
# A hands-free turn ends after this much silence. AssemblyAI's own end-of-turn
# detection fired at the pause in "hey spooky, where is...", losing the question.
HANDS_FREE_TURN_END_SILENCE_SECONDS = 0.7
# While hands-free is on, the log says this often how loud the microphone is
# against what counts as speech, so "it doesn't hear me" can be diagnosed.
HANDS_FREE_HEARING_REPORT_MILLISECONDS = 20_000
# A hands-free "turn" that is only these sounds (a cough heard as "um") is ignored.
FILLER_WORDS = {"um", "umm", "uh", "uhh", "hmm", "hm", "mm", "mhm", "ah", "oh", "er", "erm"}



class _PageChangedBeforeVisuals(Exception):
    """The user moved to another page before Spooky showed anything about the old one."""


@dataclass
class _AnswerSoFar:
    """What one streamed answer has said and shown so far (response thread only)."""

    spoken_pieces: list[str] = field(default_factory=list)
    has_visuals: bool = False
    pointing: PointingParseResult | None = None


class CompanionManager(QObject):
    voice_state_changed = Signal(object)
    # Shown as a tray balloon, for problems the user has to fix (mic blocked, bad key).
    user_facing_error = Signal(str)
    # Asks the panel to close (pressing the hotkey, starting onboarding).
    panel_dismiss_requested = Signal()
    hands_free_mode_changed = Signal(bool)
    # Proxy mode: signed in or out, plan or questions left changed (main thread).
    account_changed = Signal()
    # Asks the tray to open the panel, where the user signs in.
    sign_in_requested = Signal()

    def __init__(self, app_configuration: AppConfiguration, user_preferences: UserPreferences) -> None:
        super().__init__()
        self.app_configuration = app_configuration
        self.user_preferences = user_preferences
        self.main_thread_invoker = MainThreadInvoker()
        self.analytics = SpookyAnalytics(app_configuration, user_preferences)

        self.voice_state = CompanionVoiceState.IDLE
        self.conversation_history: list[ConversationExchange] = []

        self.buddy_overlay_window = BuddyOverlayWindow()
        self.buddy_overlay_window.navigation_finished.connect(self._schedule_transient_hide_if_needed)
        # The taskbar keeps raising itself; this keeps the buddy and drawings above it.
        self.top_layer_keeper = TopLayerKeeper()
        self.top_layer_keeper.keep_on_top(self.buddy_overlay_window)
        # Claude's on-screen explanations: lines, rings, regions and labels drawn as it talks.
        # They stay while Spooky is talking and clear once it stops, like HeyClicky.
        self.drawing_board = DrawingBoard(
            self.top_layer_keeper, is_speech_playing=lambda: self.elevenlabs_tts_client.is_playing
        )
        # The buddy holds the pen: it moves with each stroke as it is drawn.
        self.buddy_overlay_window.set_pen_position_provider(self.drawing_board.pen_position)
        # Watches the window an answer is about: drawings follow scrolling, and
        # switching to another page stops an explanation that no longer fits.
        self.screen_change_watcher = ScreenChangeWatcher()
        self.screen_change_watcher.content_moved.connect(self.drawing_board.move_drawings)
        self.screen_change_watcher.page_changed.connect(self._handle_page_changed)
        self.drawing_board.became_empty.connect(self._stop_watching_if_answer_finished)
        # True once the current answer turned out to draw or point (main thread only).
        self.is_current_answer_about_screen = False

        # Proxy mode: who is signed in, and their questions left. Every worker request carries its token.
        self.spooky_account = SpookyAccount(app_configuration)
        self.spooky_account.add_change_listener(
            lambda: self.main_thread_invoker.run_later(self._handle_account_changed)
        )
        self.claude_vision_client = ClaudeVisionClient(
            app_configuration, model=user_preferences.selected_claude_model, spooky_account=self.spooky_account
        )
        # Everything Spooky plays, so the echo canceller can take it back out of the microphone.
        self.playback_reference = PlaybackReference()
        self.elevenlabs_tts_client = ElevenLabsTTSClient(
            app_configuration, self.playback_reference, spooky_account=self.spooky_account
        )
        self.spoken_acknowledgements = SpokenAcknowledgements(self.elevenlabs_tts_client)
        self.has_started_preparing_acknowledgements = False
        self.transcription_provider = create_transcription_provider(app_configuration, self.spooky_account)
        logger.info("Speech to text: %s", self.transcription_provider.display_name)

        self.echo_canceller = EchoCanceller(self.playback_reference)
        self.microphone_capture = MicrophoneCapture(
            on_audio_chunk=self._handle_microphone_chunk,
            on_audio_power_level=self._forward_audio_power_level,
            echo_canceller=self.echo_canceller,
        )
        self.push_to_talk_shortcut_monitor = PushToTalkShortcutMonitor(
            app_configuration.push_to_talk_modifier_keys,
            on_shortcut_transition=lambda transition: self.main_thread_invoker.run_later(
                lambda: self._handle_shortcut_transition(transition)
            ),
            on_triple_control_tap=lambda: self.main_thread_invoker.run_later(self.toggle_hands_free_mode),
        )

        # Hands-free mode: always listening, no key to hold.
        self.hands_free_listener = HandsFreeListener(
            on_speech_started=lambda: self.main_thread_invoker.run_later(self._begin_hands_free_turn),
            on_turn_ended=lambda: self.main_thread_invoker.run_later(self._end_hands_free_turn),
            turn_end_silence_seconds=HANDS_FREE_TURN_END_SILENCE_SECONDS,
        )
        self.voice_status_pill = VoiceStatusPill()
        self.top_layer_keeper.keep_on_top(self.voice_status_pill)
        self.hearing_report_timer = QTimer(self)
        self.hearing_report_timer.setInterval(HANDS_FREE_HEARING_REPORT_MILLISECONDS)
        self.hearing_report_timer.timeout.connect(self._log_what_hands_free_hears)
        # Counted on the audio thread, read and reset by the report.
        self.microphone_chunks_since_report = 0
        # Read on the audio thread; only ever switched on the main thread.
        self.is_hands_free_enabled = False
        self.is_push_to_talk_held = False
        self.is_active_session_hands_free = False
        # The last hands-free question, while Spooky hasn't started answering it.
        # If the user goes on talking, it was only a pause: the two are joined.
        self.unanswered_hands_free_transcript: str | None = None
        self.hands_free_transcript_to_continue: str | None = None

        self.active_transcription_session: StreamingTranscriptionSession | None = None
        # Set when the user speaks again, so the previous reply stops wherever it is.
        self.current_response_cancellation_event: threading.Event | None = None
        # Pointing refinements still running (main thread only), so transient mode
        # doesn't fade the buddy out before it has flown to its target.
        self.pending_pointing_refinement_count = 0

        # Transient mode: when the cursor is switched off, the buddy fades in for
        # one interaction and fades out a second after everything finishes.
        self.transient_hide_timer = QTimer(self)
        self.transient_hide_timer.setSingleShot(True)
        self.transient_hide_timer.timeout.connect(self._hide_overlay_if_still_quiet)

        self.onboarding_video_window: OnboardingVideoWindow | None = None
        self.onboarding_music_player: OnboardingMusicPlayer | None = None
        self.is_onboarding_prompt_showing = False

    # MARK: - Lifecycle

    def start(self) -> None:
        self.analytics.track_app_opened()
        self.push_to_talk_shortcut_monitor.start()
        self.claude_vision_client.warm_up_connection_in_background()
        self.transcription_provider.prepare_next_session_in_background()
        # Through the worker, the clips need a signed-in user; otherwise they're made after signing in.
        self._prepare_acknowledgements_once_signed_in()
        if self.spooky_account.is_signed_in:
            self.refresh_account_in_background()
        # Returning users get the cursor straight away; first-time users meet it via Start.
        if self.has_completed_onboarding and has_microphone_permission() and self.is_spooky_cursor_enabled:
            self.buddy_overlay_window.show_buddy(play_welcome_message=False)

    def stop(self) -> None:
        self.push_to_talk_shortcut_monitor.stop()
        self.is_hands_free_enabled = False
        self._cancel_current_dictation()
        self._cancel_current_response()
        self._tear_down_onboarding_video()
        self._stop_onboarding_music()
        self.buddy_overlay_window.hide_immediately()

    # MARK: - Panel actions

    @property
    def has_completed_onboarding(self) -> bool:
        return self.user_preferences.has_completed_onboarding

    @property
    def is_overlay_visible(self) -> bool:
        return self.buddy_overlay_window.is_showing

    @property
    def selected_claude_model(self) -> str:
        return self.user_preferences.selected_claude_model

    def set_selected_claude_model(self, model_id: str) -> None:
        self.user_preferences.selected_claude_model = model_id
        self.claude_vision_client.model = model_id

    @property
    def is_spooky_cursor_enabled(self) -> bool:
        return self.user_preferences.is_spooky_cursor_enabled

    def set_spooky_cursor_enabled(self, enabled: bool) -> None:
        self.user_preferences.is_spooky_cursor_enabled = enabled
        self.transient_hide_timer.stop()
        if enabled:
            if not self.buddy_overlay_window.is_showing:
                self.buddy_overlay_window.show_buddy(play_welcome_message=False)
        else:
            self.buddy_overlay_window.fade_out_and_hide()
        self.voice_state_changed.emit(self.voice_state)

    def submit_email(self, email: str) -> None:
        """Keeps the email locally and, if SPOOKY_EMAIL_SIGNUP_URL is set, posts it there."""
        trimmed_email = email.strip()
        if not trimmed_email:
            return
        self.user_preferences.submitted_email = trimmed_email
        email_signup_url = self.app_configuration.email_signup_url
        if not email_signup_url:
            return

        def post_email() -> None:
            try:
                httpx.post(email_signup_url, json={"email": trimmed_email}, timeout=15)
            except Exception as error:
                logger.warning("Email signup failed: %s", error)

        threading.Thread(target=post_email, name="email-signup", daemon=True).start()

    # MARK: - Account (proxy mode)

    @property
    def needs_sign_in(self) -> bool:
        return self.spooky_account.is_required and not self.spooky_account.is_signed_in

    def run_account_request_in_background(
        self, account_request: Callable[[], object], on_success: Callable[[object], None], on_failure: Callable[[Exception], None]
    ) -> None:
        """Runs a blocking account call off the main thread; the callbacks run back on the main thread."""

        def run_request() -> None:
            try:
                request_result = account_request()
            except Exception as error:
                if not isinstance(error, SpookyAccountError):
                    logger.exception("Account request failed")
                self.main_thread_invoker.run_later(lambda failure=error: on_failure(failure))
                return
            self.main_thread_invoker.run_later(lambda: on_success(request_result))

        threading.Thread(target=run_request, name="spooky-account", daemon=True).start()

    def refresh_account_in_background(self) -> None:
        self.run_account_request_in_background(
            self.spooky_account.refresh_status,
            on_success=lambda account_status: None,
            on_failure=lambda error: logger.info("Could not refresh the account: %s", error),
        )

    def sign_out(self) -> None:
        self.set_hands_free_enabled(False)
        self.spooky_account.sign_out()

    def _prepare_acknowledgements_once_signed_in(self) -> None:
        if self.has_started_preparing_acknowledgements or self.needs_sign_in:
            return
        if self.app_configuration.speak_acknowledgements:
            self.has_started_preparing_acknowledgements = True
            self.spoken_acknowledgements.prepare_in_background()

    def _handle_account_changed(self) -> None:
        if self.spooky_account.is_signed_in and not self.has_started_preparing_acknowledgements:
            # Signed in for the first time this run: the clips and the first token couldn't be fetched before.
            self._prepare_acknowledgements_once_signed_in()
            self.transcription_provider.prepare_next_session_in_background()
        self.account_changed.emit()

    def _ask_to_sign_in(self) -> None:
        logger.info("Not signed in: opening the panel to sign in")
        self.sign_in_requested.emit()

    # MARK: - Onboarding

    def trigger_onboarding(self) -> None:
        """First run, from the panel's Start button."""
        self.panel_dismiss_requested.emit()
        self.user_preferences.has_completed_onboarding = True
        self.analytics.track_onboarding_started()
        self._start_onboarding_sequence()

    def replay_onboarding(self) -> None:
        """From the panel's "Watch Onboarding Again" link."""
        self.panel_dismiss_requested.emit()
        self.analytics.track_onboarding_replayed()
        self._start_onboarding_sequence()

    def _start_onboarding_sequence(self) -> None:
        self._tear_down_onboarding_video()
        self._start_onboarding_music()
        self.buddy_overlay_window.hide_immediately()
        self.buddy_overlay_window.show_buddy(
            play_welcome_message=True,
            on_welcome_finished=self._setup_onboarding_video,
        )
        self.voice_state_changed.emit(self.voice_state)

    def _start_onboarding_music(self) -> None:
        self._stop_onboarding_music()
        music_file_path = self.app_configuration.onboarding_music_file_path
        if not music_file_path:
            return
        self.onboarding_music_player = OnboardingMusicPlayer(music_file_path)
        self.onboarding_music_player.play()

    def _stop_onboarding_music(self) -> None:
        if self.onboarding_music_player is not None:
            self.onboarding_music_player.stop()
            self.onboarding_music_player = None

    def _setup_onboarding_video(self) -> None:
        video_url = self.app_configuration.onboarding_video_url
        if not video_url:
            self._start_onboarding_prompt()
            return
        self.onboarding_video_window = OnboardingVideoWindow(video_url)
        self.onboarding_video_window.demo_moment_reached.connect(self._handle_onboarding_demo_moment)
        self.onboarding_video_window.playback_finished.connect(self._handle_onboarding_video_finished)
        self.onboarding_video_window.start_playback()

    def _handle_onboarding_demo_moment(self) -> None:
        self.analytics.track_onboarding_demo_triggered()
        self.perform_onboarding_demo_interaction()

    def _handle_onboarding_video_finished(self) -> None:
        self.analytics.track_onboarding_video_completed()
        self.onboarding_video_window = None
        QTimer.singleShot(300, self._start_onboarding_prompt)

    def _tear_down_onboarding_video(self) -> None:
        if self.onboarding_video_window is not None:
            self.onboarding_video_window.stop_and_close()
            self.onboarding_video_window = None

    @property
    def is_onboarding_video_playing(self) -> bool:
        return self.onboarding_video_window is not None

    def _start_onboarding_prompt(self) -> None:
        shortcut_text = " + ".join(self.app_configuration.push_to_talk_modifier_keys)
        self.is_onboarding_prompt_showing = True
        self.buddy_overlay_window.show_onboarding_prompt(f"press {shortcut_text} and introduce yourself")

    def perform_onboarding_demo_interaction(self) -> None:
        """Screenshot the cursor's screen and have Claude fly the buddy to something fun on it."""
        if self.voice_state not in (CompanionVoiceState.IDLE, CompanionVoiceState.RESPONDING):
            return  # never interrupt a live voice exchange

        def run_demo() -> None:
            try:
                screen_captures = self.main_thread_invoker.run_and_wait(capture_all_screens_as_jpeg)
                # Only the cursor screen, so Claude can't pick something on a monitor we can't reach.
                cursor_screen_capture = next((capture for capture in screen_captures if capture.is_cursor_screen), None)
                if cursor_screen_capture is None:
                    logger.info("Onboarding demo: no cursor screen found")
                    return
                full_response_text = self.claude_vision_client.analyze_images_streaming(
                    labeled_images=[self._build_labeled_image(cursor_screen_capture)],
                    system_prompt=ONBOARDING_DEMO_SYSTEM_PROMPT,
                    conversation_history=[],
                    user_prompt=ONBOARDING_DEMO_USER_PROMPT,
                    on_text_chunk=lambda accumulated_text: None,
                    cancellation_event=threading.Event(),
                    # The demo isn't the user's question, so it uses none of their credits.
                    request_kind=REQUEST_KIND_ONBOARDING_DEMO,
                )
                parse_result = parse_pointing_tag(full_response_text)
                if parse_result.coordinate_in_screenshot_pixels is None:
                    logger.info("Onboarding demo: no element to point at")
                    return
                target_position = self._map_to_screen_point(cursor_screen_capture, parse_result.coordinate_in_screenshot_pixels)
                logger.info("Onboarding demo: pointing at %r — %r", parse_result.element_label, parse_result.spoken_text)
                # Claude's comment becomes the bubble text instead of a random "right here!".
                self.main_thread_invoker.run_later(
                    lambda: self.buddy_overlay_window.navigate_to_screen_point(
                        target_position, bubble_text=parse_result.spoken_text
                    )
                )
            except Exception:
                logger.exception("Onboarding demo failed")

        threading.Thread(target=run_demo, name="onboarding-demo", daemon=True).start()

    # MARK: - Voice state

    def _set_voice_state(self, voice_state: CompanionVoiceState) -> None:
        if self.voice_state == voice_state:
            return
        self.voice_state = voice_state
        self.buddy_overlay_window.set_voice_state(voice_state)
        if self.is_hands_free_enabled:
            self.voice_status_pill.set_voice_state(voice_state)
        self.voice_state_changed.emit(voice_state)

    # MARK: - Hands-free mode

    def toggle_hands_free_mode(self) -> None:
        self.set_hands_free_enabled(not self.is_hands_free_enabled)

    def set_hands_free_enabled(self, enabled: bool) -> None:
        if enabled and self.needs_sign_in:
            self._ask_to_sign_in()
            # Puts the tray menu and panel checkboxes back to off.
            self.hands_free_mode_changed.emit(False)
            return
        if enabled == self.is_hands_free_enabled:
            return
        self.is_hands_free_enabled = enabled
        self.hands_free_listener.end_turn()
        if enabled:
            if not self._update_microphone():
                return
            self.voice_status_pill.show_hands_free_on(self.voice_state)
            self.microphone_chunks_since_report = 0
            self.hearing_report_timer.start()
            logger.info(
                "Hands-free mode on (%s)",
                "you can talk over Spooky"
                if self.echo_canceller.is_available
                else "no echo cancellation: Spooky stops listening while it talks",
            )
        else:
            if self.active_transcription_session is not None and self.is_active_session_hands_free:
                self._cancel_current_dictation()
                if self.voice_state == CompanionVoiceState.LISTENING:
                    self._set_voice_state(CompanionVoiceState.IDLE)
            self._update_microphone()
            self.voice_status_pill.show_hands_free_off()
            self.hearing_report_timer.stop()
            logger.info("Hands-free mode off")
        self.hands_free_mode_changed.emit(self.is_hands_free_enabled)

    def _update_microphone(self) -> bool:
        """Opens the microphone while push-to-talk is held or hands-free is on; closes it otherwise."""
        is_microphone_needed = self.is_hands_free_enabled or self.is_push_to_talk_held
        if not is_microphone_needed:
            self.microphone_capture.stop()
            return True
        try:
            self.microphone_capture.start()
            return True
        except MicrophoneUnavailableError as error:
            logger.error("%s", error)
            self.user_facing_error.emit(str(error))
            if self.is_hands_free_enabled:
                self.is_hands_free_enabled = False
                self.voice_status_pill.show_hands_free_off()
                self.hearing_report_timer.stop()
                self.hands_free_mode_changed.emit(False)
            return False

    def _log_what_hands_free_hears(self) -> None:
        chunk_count, self.microphone_chunks_since_report = self.microphone_chunks_since_report, 0
        if chunk_count == 0:
            logger.warning("Hands-free: the microphone sent no audio in the last %d s", HANDS_FREE_HEARING_REPORT_MILLISECONDS // 1000)
            return
        loudest_level, speech_threshold, background_level = self.hands_free_listener.take_hearing_report()
        logger.info(
            "Hands-free hearing: loudest sound %.4f, speech needs %.4f (room background %.4f), %d chunks",
            loudest_level,
            speech_threshold,
            background_level,
            chunk_count,
        )

    def _handle_microphone_chunk(
        self, pcm16_audio_bytes: bytes, capture_start_time: float, level_before_echo_cancelling: float
    ) -> None:
        # Runs on the audio thread. Each attribute is read once, which keeps this race-free enough.
        self.microphone_chunks_since_report += 1
        if self.is_push_to_talk_held:
            transcription_session = self.active_transcription_session
            if transcription_session is not None:
                transcription_session.append_audio_chunk(pcm16_audio_bytes)
            return
        if not self.is_hands_free_enabled:
            return
        chunk_end_time = capture_start_time + len(pcm16_audio_bytes) / 2 / MICROPHONE_SAMPLE_RATE
        is_spooky_audible = self.playback_reference.is_playing_during(capture_start_time - ECHO_TAIL_SECONDS, chunk_end_time)
        if is_spooky_audible and not self.echo_canceller.can_hear_the_user_over_spooky:
            # Without (or before it has learned) echo cancellation, Spooky's own voice would sound like the user.
            return
        self.hands_free_listener.process_chunk(pcm16_audio_bytes, is_spooky_audible, level_before_echo_cancelling)

    def _begin_hands_free_turn(self) -> None:
        """The user started talking with hands-free on: interrupt Spooky if needed and transcribe the turn."""
        if not self.is_hands_free_enabled or self.is_push_to_talk_held or self.is_onboarding_video_playing:
            self.hands_free_listener.end_turn()
            return
        if self.active_transcription_session is not None:
            return
        if self.voice_state == CompanionVoiceState.PROCESSING and self.unanswered_hands_free_transcript:
            # Spooky hadn't started answering: the user only paused, and this continues the question.
            self.hands_free_transcript_to_continue = self.unanswered_hands_free_transcript
            logger.info("Hands-free: you kept talking, so the last question continues")
        elif self.current_response_cancellation_event is not None or self.elevenlabs_tts_client.is_playing:
            logger.info("Barge-in: you talked over Spooky, so it stopped")
        else:
            logger.info("Hands-free: heard you start talking")
        self.unanswered_hands_free_transcript = None
        self._prepare_for_new_question()

        transcription_session = self._create_transcription_session()
        self.active_transcription_session = transcription_session
        self.is_active_session_hands_free = True
        transcription_session.start()
        self.hands_free_listener.attach_turn_audio_sink(transcription_session.append_audio_chunk)
        self._set_voice_state(CompanionVoiceState.LISTENING)
        self._warm_up_connections()

    def _end_hands_free_turn(self) -> None:
        """The user has stopped talking: get the transcript, as letting go of the keys does."""
        if self.active_transcription_session is None or not self.is_active_session_hands_free:
            return
        self._set_voice_state(CompanionVoiceState.PROCESSING)
        self.active_transcription_session.request_final_transcript()

    def _warm_up_connections(self) -> None:
        """While the user is still talking, so the answer doesn't wait for handshakes."""
        self.claude_vision_client.warm_up_connection_in_background()
        self.elevenlabs_tts_client.warm_up_connection_in_background()

    # MARK: - Push to talk

    def _handle_shortcut_transition(self, transition: ShortcutTransition) -> None:
        if transition == ShortcutTransition.PRESSED:
            self._start_push_to_talk()
        elif transition == ShortcutTransition.RELEASED:
            self.analytics.track_push_to_talk_released()
            self._finish_push_to_talk()
        elif transition == ShortcutTransition.CANCELLED:
            logger.info("Push-to-talk cancelled: another key was pressed with the shortcut")
            self._cancel_current_dictation()
            self._set_voice_state(CompanionVoiceState.IDLE)
            self._schedule_transient_hide_if_needed()

    def _start_push_to_talk(self) -> None:
        if self.is_push_to_talk_held:
            return
        # Don't register push-to-talk while the onboarding video is playing.
        if self.is_onboarding_video_playing:
            return
        if self.needs_sign_in:
            # Nothing can reach the worker yet, so don't record a question that can't be answered.
            self._ask_to_sign_in()
            return
        if self.active_transcription_session is not None:
            if not self.is_active_session_hands_free:
                return
            # Holding the keys takes over from a hands-free turn in progress.
            self._cancel_current_dictation()

        self._prepare_for_new_question()
        self.analytics.track_push_to_talk_started()

        transcription_session = self._create_transcription_session()
        self.active_transcription_session = transcription_session
        self.is_push_to_talk_held = True
        transcription_session.start()

        if not self._update_microphone():
            self._cancel_current_dictation()
            self._set_voice_state(CompanionVoiceState.IDLE)
            return

        self._set_voice_state(CompanionVoiceState.LISTENING)
        self._warm_up_connections()

    def _prepare_for_new_question(self) -> None:
        """Interrupts whatever Spooky was saying or doing, before listening to a new question."""
        self.transient_hide_timer.stop()
        if not self.buddy_overlay_window.is_showing:
            # Cursor switched off: bring the buddy back just for this interaction.
            self.buddy_overlay_window.show_buddy(play_welcome_message=False)

        self.panel_dismiss_requested.emit()

        self._cancel_current_response()
        self.elevenlabs_tts_client.stop_playback()
        self.buddy_overlay_window.cancel_navigation()
        # A new question gets a clean board (and a clean screenshot to look at).
        self.drawing_board.clear_now()
        self.screen_change_watcher.stop_watching()
        self.is_current_answer_about_screen = False

        if self.is_onboarding_prompt_showing:
            self.is_onboarding_prompt_showing = False
            self.buddy_overlay_window.dismiss_bubble()

    def _create_transcription_session(self) -> StreamingTranscriptionSession:
        # Each session uses up the prepared token; get the next one ready.
        self.transcription_provider.prepare_next_session_in_background()
        transcription_session = self.transcription_provider.create_session(
            keyterms=TRANSCRIPTION_KEYTERMS,
            on_transcript_update=lambda transcript_text: None,  # waveform-only UI, like the original
            on_final_transcript_ready=lambda final_transcript: self.main_thread_invoker.run_later(
                lambda: self._handle_final_transcript(transcription_session, final_transcript)
            ),
            on_error=lambda error: self.main_thread_invoker.run_later(
                lambda: self._handle_transcription_error(transcription_session, error)
            ),
        )
        return transcription_session

    def _finish_push_to_talk(self) -> None:
        if not self.is_push_to_talk_held or self.active_transcription_session is None:
            return
        self.is_push_to_talk_held = False
        # With hands-free on, the microphone stays open; the listener starts fresh after this question.
        self.hands_free_listener.end_turn()
        self._update_microphone()
        self._set_voice_state(CompanionVoiceState.PROCESSING)
        self.active_transcription_session.request_final_transcript()

    def _cancel_current_dictation(self) -> None:
        self.is_push_to_talk_held = False
        if self.active_transcription_session is not None:
            self.active_transcription_session.cancel()
            self.active_transcription_session = None
        if self.is_active_session_hands_free:
            self.is_active_session_hands_free = False
            self.hands_free_listener.end_turn()
        self._update_microphone()

    def _forward_audio_power_level(self, audio_power_level: float) -> None:
        self.buddy_overlay_window.set_audio_power_level(audio_power_level)
        self.voice_status_pill.set_audio_power_level(audio_power_level)

    def _handle_final_transcript(self, transcription_session: StreamingTranscriptionSession, final_transcript: str) -> None:
        if transcription_session is not self.active_transcription_session:
            return  # an older, cancelled session finishing late
        self.active_transcription_session = None
        was_hands_free_turn = self.is_active_session_hands_free
        self.is_active_session_hands_free = False

        final_transcript = final_transcript.strip()
        if was_hands_free_turn:
            # Listen for the next turn straight away, even while Spooky thinks and talks.
            self.hands_free_listener.end_turn()
            if _is_only_filler_words(final_transcript):
                final_transcript = ""
            if self.hands_free_transcript_to_continue:
                final_transcript = f"{self.hands_free_transcript_to_continue} {final_transcript}".strip()
                self.hands_free_transcript_to_continue = None

        if not final_transcript:
            logger.info("Push-to-talk ended with no speech" if not was_hands_free_turn else "Hands-free: nothing said")
            self._set_voice_state(CompanionVoiceState.IDLE)
            self._schedule_transient_hide_if_needed()
            return

        logger.info("Companion received transcript: %s", final_transcript)
        self.unanswered_hands_free_transcript = final_transcript if was_hands_free_turn else None
        self.analytics.track_user_message_sent(final_transcript)
        self._send_transcript_to_claude_with_screenshot(final_transcript)

    def _handle_transcription_error(self, transcription_session: StreamingTranscriptionSession, error: Exception) -> None:
        if transcription_session is not self.active_transcription_session:
            return
        self._cancel_current_dictation()
        self._set_voice_state(CompanionVoiceState.IDLE)
        self.user_facing_error.emit(f"Speech recognition failed: {error}")
        self._schedule_transient_hide_if_needed()

    # MARK: - AI response pipeline

    def _cancel_current_response(self) -> None:
        if self.current_response_cancellation_event is not None:
            self.current_response_cancellation_event.set()
            self.current_response_cancellation_event = None

    def _send_transcript_to_claude_with_screenshot(self, transcript: str) -> None:
        self._cancel_current_response()
        self.elevenlabs_tts_client.stop_playback()
        cancellation_event = threading.Event()
        self.current_response_cancellation_event = cancellation_event
        self._set_voice_state(CompanionVoiceState.PROCESSING)

        threading.Thread(
            target=self._run_response_pipeline,
            args=(transcript, cancellation_event, list(self.conversation_history)),
            name="claude-response",
            daemon=True,
        ).start()

    @staticmethod
    def _build_labeled_image(screen_capture: ScreenCapture) -> LabeledImage:
        # Label each image with its real pixel size so Claude's coordinates match the image.
        return LabeledImage(
            image_bytes=screen_capture.jpeg_image_bytes,
            label=(
                f"{screen_capture.label} (image dimensions: "
                f"{screen_capture.screenshot_width_in_pixels}x{screen_capture.screenshot_height_in_pixels} pixels)"
            ),
        )

    @staticmethod
    def _map_to_screen_point(screen_capture: ScreenCapture, coordinate_in_screenshot_pixels) -> QPointF:
        screen_geometry = screen_capture.screen_geometry
        target_x, target_y = map_screenshot_point_to_screen_point(
            coordinate_in_screenshot_pixels,
            screen_capture.screenshot_width_in_pixels,
            screen_capture.screenshot_height_in_pixels,
            screen_geometry.x(),
            screen_geometry.y(),
            screen_geometry.width(),
            screen_geometry.height(),
        )
        return QPointF(target_x, target_y)

    def _run_response_pipeline(
        self,
        transcript: str,
        cancellation_event: threading.Event,
        conversation_history_snapshot: list[ConversationExchange],
    ) -> None:
        """
        Runs on a background thread. Every UI change goes through the main-thread invoker.

        The reply is spoken while Claude is still writing it: each finished
        piece (see ai/speech_segmenter.py) goes straight to the voice, and its
        drawings start the moment its audio does.
        """
        streaming_speech: StreamingSpeech | None = None
        try:
            screen_captures: list[ScreenCapture] = self.main_thread_invoker.run_and_wait(
                self._capture_screens_and_start_watching
            )
            if cancellation_event.is_set():
                return

            def resolve_screen_capture(screen_number: int | None) -> ScreenCapture:
                return self._pick_target_screen_capture(screen_captures, screen_number)

            drawing_plan_session = DrawingPlanSession(resolve_screen_capture)
            speech_segmenter = SpeechSegmenter()
            answer_so_far = _AnswerSoFar()
            streaming_speech = self.elevenlabs_tts_client.start_streaming_speech(
                on_speech_error=lambda error: self._handle_speech_error(cancellation_event, error)
            )
            if self.app_configuration.speak_acknowledgements:
                acknowledgement_timer = threading.Timer(
                    ACKNOWLEDGEMENT_DELAY_SECONDS,
                    lambda: self._acknowledge_if_still_waiting(streaming_speech, cancellation_event),
                )
                acknowledgement_timer.daemon = True
                acknowledgement_timer.start()

            def speak_piece(piece_text: str, is_final_piece: bool) -> None:
                drawing_script = parse_drawing_script(piece_text)
                piece_spoken_text = drawing_script.spoken_text
                if is_final_piece:
                    # The [POINT] tag closes the reply, so it can only be in the last piece.
                    answer_so_far.pointing = parse_pointing_tag(piece_spoken_text)
                    piece_spoken_text = answer_so_far.pointing.spoken_text
                piece_drawing_commands = drawing_script.drawing_commands
                if piece_drawing_commands and not answer_so_far.has_visuals:
                    if self.screen_change_watcher.has_page_changed:
                        # The user moved to another page while Claude was looking at the old one.
                        raise _PageChangedBeforeVisuals()
                    answer_so_far.has_visuals = True
                    self.main_thread_invoker.run_later(lambda: self._mark_answer_about_screen(cancellation_event))
                if piece_spoken_text:
                    answer_so_far.spoken_pieces.append(piece_spoken_text)

                def start_piece(speech_timing: SpeechTiming) -> None:
                    # Playback thread: this piece's audio has just started.
                    if cancellation_event.is_set():
                        return
                    self.main_thread_invoker.run_later(
                        lambda: self._handle_answer_started_speaking(cancellation_event)
                    )
                    if piece_drawing_commands:
                        planned_drawings = drawing_plan_session.plan_piece(
                            piece_drawing_commands,
                            speech_timing.playback_start_time,
                            speech_timing.seconds_into_speech_for_character,
                        )
                        self.main_thread_invoker.run_later(lambda: self._show_drawings(cancellation_event, planned_drawings))

                if piece_spoken_text.strip() or piece_drawing_commands:
                    # A piece with only visuals is queued as a silent piece, so it is drawn
                    # once the words before it have been said, not straight away.
                    streaming_speech.add_piece(piece_spoken_text, start_piece)

            def speak_ready_pieces(accumulated_text: str) -> None:
                for piece_text in speech_segmenter.take_ready_segments(accumulated_text):
                    speak_piece(piece_text, is_final_piece=False)

            full_response_text = self.claude_vision_client.analyze_images_streaming(
                labeled_images=[self._build_labeled_image(screen_capture) for screen_capture in screen_captures],
                system_prompt=COMPANION_VOICE_RESPONSE_SYSTEM_PROMPT,
                conversation_history=conversation_history_snapshot,
                user_prompt=transcript,
                on_text_chunk=speak_ready_pieces,
                cancellation_event=cancellation_event,
            )
            if cancellation_event.is_set():
                return
            speak_piece(speech_segmenter.take_final_segment(full_response_text), is_final_piece=True)
            streaming_speech.finish()
            logger.info("Claude reply: %s", full_response_text)
            if answer_so_far.has_visuals:
                logger.info("Explained visually in %d spoken piece(s)", speech_segmenter.handed_out_segment_count)

            spoken_text = " ".join(answer_so_far.spoken_pieces)
            pointing = answer_so_far.pointing
            if pointing is not None and pointing.coordinate_in_screenshot_pixels is not None:
                target_screen_capture = self._pick_target_screen_capture(screen_captures, pointing.screen_number)
                rough_target_position = self._map_to_screen_point(
                    target_screen_capture, pointing.coordinate_in_screenshot_pixels
                )
                logger.info(
                    "Element pointing: %s -> (%d, %d) %r",
                    pointing.coordinate_in_screenshot_pixels,
                    rough_target_position.x(),
                    rough_target_position.y(),
                    pointing.element_label,
                )
                self.analytics.track_element_pointed(pointing.element_label)
                self.main_thread_invoker.run_later(lambda: self._mark_answer_about_screen(cancellation_event))
                # Started from the main thread, which owns the pending-refinement count.
                self.main_thread_invoker.run_later(
                    lambda: self._refine_and_point_in_background(
                        cancellation_event,
                        target_screen_capture,
                        rough_target_position,
                        pointing.element_label,
                        spoken_text,
                    )
                )
            else:
                logger.info("Element pointing: %s", pointing.element_label if pointing else "no element")
                if not answer_so_far.has_visuals:
                    # A plain spoken answer still fits if the user moves on, so nothing to watch.
                    self.main_thread_invoker.run_later(self.screen_change_watcher.stop_watching)

            self.main_thread_invoker.run_later(lambda: self._remember_exchange(transcript, spoken_text))
            self.analytics.track_ai_response_received(spoken_text)
        except _PageChangedBeforeVisuals:
            logger.info("Screen changed while thinking; not giving the answer about the old screen")
            if streaming_speech is not None:
                streaming_speech.stop()
            self.main_thread_invoker.run_later(lambda: self.buddy_overlay_window.show_short_message(SCREEN_CHANGED_BUBBLE_TEXT))
            try:
                self.elevenlabs_tts_client.speak_text(SCREEN_CHANGED_UTTERANCE)
            except Exception as error:
                logger.error("ElevenLabs TTS error: %s", error)
        except ClaudeResponseCancelled:
            return
        except SpookyAccountError as error:
            logger.info("The worker turned the question down: %s", error)
            if streaming_speech is not None:
                streaming_speech.stop()
            if not cancellation_event.is_set():
                self._explain_account_refusal(error)
        except Exception as error:
            logger.exception("Companion response failed")
            self.analytics.track_response_error(str(error))
            if streaming_speech is not None:
                streaming_speech.stop()
            if not cancellation_event.is_set():
                speak_with_windows_system_voice(ERROR_FALLBACK_UTTERANCE)
        finally:
            if cancellation_event.is_set() and streaming_speech is not None:
                streaming_speech.stop()
            if not cancellation_event.is_set():
                self.main_thread_invoker.run_later(lambda: self._finish_response(cancellation_event))

    def _explain_account_refusal(self, account_error: SpookyAccountError) -> None:
        """Response thread: say why there is no answer (out of questions, signed out), in Spooky's voice if possible."""
        if isinstance(account_error, OutOfQuestionsError):
            utterance = OUT_OF_QUESTIONS_UTTERANCE
            self.main_thread_invoker.run_later(
                lambda: self.buddy_overlay_window.show_short_message(OUT_OF_QUESTIONS_BUBBLE_TEXT)
            )
        elif isinstance(account_error, SignInRequiredError):
            utterance = SIGN_IN_NEEDED_UTTERANCE
            self.main_thread_invoker.run_later(self._ask_to_sign_in)
        elif isinstance(account_error, WorkerRateLimitedError):
            utterance = RATE_LIMITED_UTTERANCE
        else:
            utterance = str(account_error) or ERROR_FALLBACK_UTTERANCE
        try:
            # Speech needs no credit, so even "you're out of questions" is said in Spooky's own voice.
            self.elevenlabs_tts_client.speak_text(utterance)
        except Exception as error:
            logger.info("Spooky's voice is unavailable (%s); using the Windows voice", error)
            speak_with_windows_system_voice(utterance)

    def _acknowledge_if_still_waiting(self, streaming_speech: StreamingSpeech, cancellation_event: threading.Event) -> None:
        """Timer thread: the answer hasn't started yet, so say "okay, one sec" (HeyClicky does the same)."""
        if cancellation_event.is_set():
            return
        acknowledgement_speech = self.spoken_acknowledgements.pick()
        if acknowledgement_speech is not None and streaming_speech.play_acknowledgement_if_nothing_queued(acknowledgement_speech):
            logger.info("Spoken acknowledgement while Claude looks")

    def _handle_speech_error(self, cancellation_event: threading.Event, error: Exception) -> None:
        """Speech synthesis thread: ElevenLabs failed for a piece. Say so once with the Windows voice."""
        self.analytics.track_tts_error(str(error))
        if not cancellation_event.is_set():
            speak_with_windows_system_voice(ERROR_FALLBACK_UTTERANCE)

    # MARK: - Keeping the answer matched to the screen

    def _capture_screens_and_start_watching(self) -> list[ScreenCapture]:
        """Main thread: the screenshot for the question, and the watch on what it shows."""
        screen_captures = capture_all_screens_as_jpeg()
        self.screen_change_watcher.start_watching(screen_captures)
        return screen_captures

    def _mark_answer_about_screen(self, cancellation_event: threading.Event) -> None:
        if cancellation_event is self.current_response_cancellation_event:
            self.is_current_answer_about_screen = True

    def _handle_page_changed(self, reason: str) -> None:
        """
        The user switched to another window or page while Spooky was explaining
        the old one. Its words and marks no longer match what they see, so stop
        and say so. (While Claude is still thinking this only sets the watcher's
        flag; the response pipeline checks it before answering.)
        """
        if not self.is_current_answer_about_screen:
            return
        self.is_current_answer_about_screen = False
        self._cancel_current_response()
        self.elevenlabs_tts_client.stop_playback()
        self.drawing_board.clear_now()
        self.buddy_overlay_window.cancel_navigation()
        self._set_voice_state(CompanionVoiceState.IDLE)
        self.buddy_overlay_window.show_short_message(SCREEN_CHANGED_BUBBLE_TEXT)
        self._schedule_transient_hide_if_needed()

    def _stop_watching_if_answer_finished(self) -> None:
        answer_still_showing = (
            self.elevenlabs_tts_client.is_playing
            or self.drawing_board.has_drawings
            or self.buddy_overlay_window.is_busy_navigating
            or self.pending_pointing_refinement_count > 0
            or self.current_response_cancellation_event is not None
        )
        if not answer_still_showing:
            self.screen_change_watcher.stop_watching()
            self.is_current_answer_about_screen = False

    def _show_drawings(self, cancellation_event: threading.Event, planned_drawings: list[PlannedDrawing]) -> None:
        if cancellation_event.is_set() or self.screen_change_watcher.has_page_changed:
            return
        # The drawings were placed on the screenshot; if the page scrolled since, move them with it.
        content_offset = self.screen_change_watcher.total_content_offset
        for planned_drawing in planned_drawings:
            move_planned_drawing(planned_drawing, content_offset.x(), content_offset.y())
        self.drawing_board.play(planned_drawings)
        # Raise right away (not at the next tick): canvases over the taskbar, buddy over the canvases.
        self.top_layer_keeper.raise_visible_widgets()

    @staticmethod
    def _pick_target_screen_capture(screen_captures: list[ScreenCapture], screen_number: int | None) -> ScreenCapture:
        if screen_number is not None and 1 <= screen_number <= len(screen_captures):
            return screen_captures[screen_number - 1]
        return next((capture for capture in screen_captures if capture.is_cursor_screen), screen_captures[0])

    def _refine_and_point_in_background(
        self,
        cancellation_event: threading.Event,
        target_screen_capture: ScreenCapture,
        rough_target_position: QPointF,
        element_label: str | None,
        spoken_text: str,
    ) -> None:
        """
        Sharpens Claude's guess onto the real control (see ai/pointing_refiner.py)
        on its own thread, so the spoken answer starts without waiting for it.
        """
        self.pending_pointing_refinement_count += 1

        def refine_then_point() -> None:
            try:
                refined_target = refine_pointing_target(
                    target_screen_capture,
                    rough_target_position,
                    element_label,
                    spoken_text,
                    self.claude_vision_client,
                    cancellation_event,
                )
                self.main_thread_invoker.run_later(
                    lambda: self._point_at_screen_location(cancellation_event, refined_target.position)
                )
            finally:
                self.main_thread_invoker.run_later(self._finish_pointing_refinement)

        threading.Thread(target=refine_then_point, name="pointing-refinement", daemon=True).start()

    def _finish_pointing_refinement(self) -> None:
        self.pending_pointing_refinement_count -= 1

    def _point_at_screen_location(self, cancellation_event: threading.Event, target_position: QPointF) -> None:
        if cancellation_event.is_set() or self.screen_change_watcher.has_page_changed:
            return
        # Follow the content if it scrolled since the screenshot.
        target_position = target_position + self.screen_change_watcher.total_content_offset
        # Leave "thinking" so the spinner doesn't come back after the flight.
        # While the answer is being spoken the state stays as it is.
        if self.voice_state == CompanionVoiceState.PROCESSING:
            self._set_voice_state(CompanionVoiceState.IDLE)
        self.buddy_overlay_window.navigate_to_screen_point(target_position, bubble_text=None)

    def _handle_answer_started_speaking(self, cancellation_event: threading.Event) -> None:
        # Not "is it the current answer": Claude often finishes writing before the voice
        # starts, and that finished answer is still the one being heard. Anything that
        # interrupts an answer sets its event, and a new question is being listened to.
        if cancellation_event.is_set() or self.active_transcription_session is not None:
            return
        # Spooky has started answering, so talking now interrupts it rather than continuing the question.
        self.unanswered_hands_free_transcript = None
        self._set_voice_state(CompanionVoiceState.RESPONDING)

    def _remember_exchange(self, transcript: str, spoken_text: str) -> None:
        # Store the reply without its [POINT] tag so it doesn't confuse later turns.
        self.conversation_history.append(
            ConversationExchange(user_transcript=transcript, assistant_response=spoken_text)
        )
        del self.conversation_history[:-MAXIMUM_CONVERSATION_HISTORY_EXCHANGES]
        logger.info("Conversation history: %d exchanges", len(self.conversation_history))

    def _finish_response(self, cancellation_event: threading.Event) -> None:
        if cancellation_event is not self.current_response_cancellation_event:
            return
        self.current_response_cancellation_event = None
        self._wait_for_speech_then_go_idle()

    def _wait_for_speech_then_go_idle(self) -> None:
        if self.current_response_cancellation_event is not None or self.active_transcription_session is not None:
            return  # a new interaction already started
        if self.elevenlabs_tts_client.is_playing:
            QTimer.singleShot(200, self._wait_for_speech_then_go_idle)
            return
        self._set_voice_state(CompanionVoiceState.IDLE)
        self._schedule_transient_hide_if_needed()
        self._stop_watching_if_answer_finished()

    # MARK: - Transient cursor mode

    def _schedule_transient_hide_if_needed(self) -> None:
        if self.user_preferences.is_spooky_cursor_enabled or not self.buddy_overlay_window.is_showing:
            return
        self.transient_hide_timer.start(1000)

    def _hide_overlay_if_still_quiet(self) -> None:
        still_busy = (
            self.voice_state != CompanionVoiceState.IDLE
            or self.elevenlabs_tts_client.is_playing
            or self.buddy_overlay_window.is_busy_navigating
            # A short answer can finish before the pointer has found its spot.
            or self.pending_pointing_refinement_count > 0
            or self.active_transcription_session is not None
            or self.is_onboarding_video_playing
        )
        if still_busy:
            self.transient_hide_timer.start(400)
            return
        if not self.user_preferences.is_spooky_cursor_enabled:
            self.buddy_overlay_window.fade_out_and_hide()


def _is_only_filler_words(transcript: str) -> bool:
    spoken_words = re.findall(r"[a-z']+", transcript.lower())
    return bool(spoken_words) and all(spoken_word in FILLER_WORDS for spoken_word in spoken_words)
