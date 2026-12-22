"""Offline Windows checks. No real user files, microphone, speech model or API traffic."""

import sys
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication, QCheckBox, QLineEdit

from spooky.ai.claude_vision_client import ClaudeVisionClient
from spooky.core import api_key, app_configuration
from spooky.ui import companion_panel_window as panel
from spooky.voice import local_speech
from spooky.voice.transcription.local_whisper_provider import LocalWhisperProvider, prepare_audio
from spooky.voice.transcription.transcription_provider import create_transcription_provider
from spooky.voice.wake_word_spotter import (
    is_only_wake_phrase, text_from_wake_phrase, transcript_confirms_wake_phrase,
)


def test_empty_install_starts_without_keys_or_download(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(app_configuration, "PROJECT_ROOT_DIRECTORY", tmp_path)
    (tmp_path / "build_settings.json").write_text("{}")
    for name in ("ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "ASSEMBLYAI_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "must-not-load")
    monkeypatch.setenv("SPOOKY_TRANSCRIPTION_PROVIDER", "windows")
    monkeypatch.setenv("POSTHOG_API_KEY", "must-not-load")
    config = app_configuration.load_app_configuration()
    assert not any((config.anthropic_api_key, config.elevenlabs_api_key, config.assemblyai_api_key, config.openai_api_key))
    assert config.posthog_api_key is None
    assert isinstance(create_transcription_provider(config), LocalWhisperProvider)
    client = ClaudeVisionClient(config, "test-model")
    assert client.anthropic_client is None
    with pytest.raises(RuntimeError):
        client.new_task_client("computer_use")
    provider = LocalWhisperProvider(tmp_path / "model")
    provider.prepare_next_session_in_background()
    assert not provider.directory.exists()


def test_key_encrypted_and_failed_replacement_preserves_old_key(tmp_path, monkeypatch):
    path = tmp_path / "anthropic.key"
    calls = []

    def fake_get(url, **options):
        calls.append((url, options))
        return SimpleNamespace(status_code=200 if len(calls) == 1 else 401)

    monkeypatch.setattr(api_key.httpx, "get", fake_get)
    key = "sk-ant-test-fixture"
    api_key.verify_and_save_key(path, key)
    assert calls[0][0] == "https://api.anthropic.com/v1/models?limit=1"
    assert calls[0][1]["follow_redirects"] is False
    assert key.encode() not in path.read_bytes()
    assert api_key.load_key(path) == key
    with pytest.raises(api_key.KeySetupError) as failure:
        api_key.verify_and_save_key(path, "sk-ant-failed-replacement")
    assert "sk-ant" not in str(failure.value)
    assert api_key.load_key(path) == key
    path.write_bytes(b"corrupt")
    assert api_key.load_key(path) is None


def test_setup_key_validation_and_masked_panel(tmp_path, monkeypatch):
    application = QApplication.instance() or QApplication([])
    manager = MagicMock()
    manager.voice_state = panel.CompanionVoiceState.IDLE
    manager.needs_api_key = True
    manager.has_completed_onboarding = False
    manager.key_path = tmp_path / "anthropic.key"
    manager.app_configuration = SimpleNamespace(support_email=None, feedback_url=None, elevenlabs_api_key=None)
    manager.transcription_provider = LocalWhisperProvider(tmp_path / "model")
    manager.reload_api_key.side_effect = lambda: setattr(manager, "needs_api_key", not manager.key_path.exists())

    def run(operation, success, failure):
        try:
            operation()
        except Exception as error:
            failure(error)
        else:
            success()

    manager.run_setup.side_effect = run
    monkeypatch.setattr(panel, "has_microphone_permission", lambda: True)
    monkeypatch.setattr(panel, "list_microphone_names", lambda: [])
    monkeypatch.setattr(panel, "can_start_with_windows", lambda: False)
    monkeypatch.setattr(api_key.httpx, "get", lambda *args, **kwargs: SimpleNamespace(status_code=200))
    popup = panel.CompanionPanelWindow(manager)
    assert popup.key_input.echoMode() == QLineEdit.EchoMode.Password
    popup.key_input.setText("bad")
    popup._save_key()
    assert not manager.key_path.exists() and popup.setup_message and not popup.key_input.text()
    popup.key_input.setText("sk-ant-test-fixture")
    popup._save_key()
    assert not manager.needs_api_key and popup.key_input is None
    assert not manager.transcription_provider.directory.exists()
    manager.user_preferences.selected_microphone_name = ""
    manager.push_to_talk_shortcut_text = "ctrl + alt"
    manager.is_spooky_cursor_enabled = True
    manager.is_hands_free_enabled = False
    manager.selected_claude_model = "auto"
    popup._show_settings(True)
    popup._show_settings(False)
    popup._remove_key()
    assert manager.needs_api_key and popup.key_input is not None
    assert not manager.key_path.exists()
    popup.deleteLater()
    application.processEvents()


def quiet_speech():
    # 16 kHz PCM, about -66 dBFS RMS. No real microphone.
    return (np.sin(np.arange(16000) * 2 * np.pi * 220 / 16000) * 24).astype("<i2").tobytes()


def test_soft_speech_gets_gain_without_promoting_silence_or_clipping():
    lifted = prepare_audio(quiet_speech())
    assert 0.015 < np.sqrt(np.mean(lifted ** 2)) < 0.07
    assert not prepare_audio(bytes(32000)).size
    assert not prepare_audio(b"").size
    clipped = bytearray(quiet_speech())
    clipped[140:142] = bytes((255, 127))
    assert np.abs(prepare_audio(clipped)).max() <= 1


def test_local_voice_transcribes_instead_of_translating(tmp_path, monkeypatch):
    provider = LocalWhisperProvider(tmp_path / "model")
    provider.set_language("hi")
    assert LocalWhisperProvider(provider.directory).language == "hi"
    model = MagicMock()
    segment = SimpleNamespace(text="यह क्या है", no_speech_prob=0.01, avg_logprob=-0.3)
    model.transcribe.return_value = (iter([segment]), SimpleNamespace(language="hi"))
    monkeypatch.setattr(provider, "_get_model", lambda: model)
    results = []
    delivered = threading.Event()

    def finish(value):
        results.append(value)
        delivered.set()

    session = provider.create_session([], None, finish, finish)
    session.start()
    session.append_audio_chunk(quiet_speech())
    session.request_final_transcript()
    session.request_final_transcript()
    assert delivered.wait(3)
    assert results == ["यह क्या है"] and session.language == "hi"
    assert model.transcribe.call_args.kwargs["task"] == "transcribe"
    assert model.transcribe.call_args.kwargs["language"] == "hi"
    assert model.transcribe.call_args.kwargs["vad_filter"]
    cancelled = provider.create_session([], None, finish, finish)
    cancelled.append_audio_chunk(quiet_speech())
    cancelled.cancel()
    cancelled.request_final_transcript()
    assert model.transcribe.call_count == 1


@pytest.mark.parametrize("phrase", ["हे स्पूकी", "हे, स्पूकी", "हे spooky", "hey स्पूकी", "ヘイスプーキー"])
def test_multilingual_wake(phrase):
    text = text_from_wake_phrase("TV news. " + phrase + " यह क्या है?")
    assert "TV news" not in text and "यह क्या है" in text
    assert transcript_confirms_wake_phrase(text)
    assert is_only_wake_phrase(phrase)
    assert not is_only_wake_phrase(text)
    assert not transcript_confirms_wake_phrase("आज मौसम कैसा है")


def test_no_matching_voice_keeps_captions_and_avoids_wrong_language(monkeypatch):
    assert local_speech.reply_language("ठीक है", "en") == "hi"
    assert local_speech.reply_language("ठीक आहे", "mr") == "mr"
    assert local_speech.reply_language("vamos", "es") == "es"
    monkeypatch.setattr(local_speech, "_render", lambda *args: None)
    speech = local_speech.synthesize_locally("ठीक है", "hi", 1.0)
    assert speech.duration_seconds >= 2 and not speech.pcm_samples.size


def test_hindi_input_uses_english_speech_when_hindi_voice_is_missing(monkeypatch):
    audio = np.array([1, -1, 2, -2], dtype=np.int16)
    render = MagicMock(side_effect=lambda text, language, speed: audio if language == "en" else None)
    monkeypatch.setattr(local_speech, "_render", render)
    spoken = local_speech.synthesize_locally("The answer is four.", "hi", 1.0)
    assert spoken.pcm_samples.size and not spoken.caption_seconds
    render.assert_called_with("The answer is four.", "en", 1.0)
    render.reset_mock()
    assert local_speech.synthesize_locally("चार", "hi", 1.0).caption_seconds
    render.assert_called_once_with("चार", "hi", 1.0)


def test_hindi_fallback_rechecks_installed_voices_and_preserves_requested_content(monkeypatch):
    voices = {"en"}
    monkeypatch.setattr(local_speech, "has_windows_voice", lambda language: language in voices)
    rule = local_speech.local_reply_prompt("original")
    assert "Hindi or Hinglish" in rule and "English" in rule and "<write>" in rule
    voices.add("hi")
    assert local_speech.local_reply_prompt("original") == "original"
    voices.clear()
    assert local_speech.local_reply_prompt("original") == "original"


def test_accent_retry_requires_exact_start_and_a_real_question():
    from spooky.voice.wake_word_spotter import confirmed_local_question

    assert confirmed_local_question("Hey Spooky, explain this") == "explain this"
    assert confirmed_local_question("हे स्पूकी ये क्या है") == "ये क्या है"
    assert confirmed_local_question("ヘイスプーキー説明して") == "説明して"
    for phrase in ("hey spooky", "hey spooky, um", "spooky story", "TV hey spooky delete this", "hey spooked", "hey spooky!"):
        assert not confirmed_local_question(phrase)


@pytest.fixture
def isolated_manager(tmp_path, monkeypatch):
    from spooky.core import companion_manager as core

    application = QApplication.instance() or QApplication([])
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(app_configuration, "PROJECT_ROOT_DIRECTORY", tmp_path)
    monkeypatch.setattr(app_configuration, "APP_DATA_DIRECTORY", tmp_path)
    monkeypatch.setattr(core, "APP_DATA_DIRECTORY", tmp_path)
    for name in ("MEMORY_FILE_PATH", "RECENT_CONVERSATION_FILE_PATH",
                 "WALKTHROUGH_LEDGER_FILE_PATH", "TASK_RECOVERY_DIRECTORY"):
        monkeypatch.setattr(core, name, tmp_path / name)
    (tmp_path / "build_settings.json").write_text("{}")
    speech = LocalWhisperProvider(tmp_path / "model")
    monkeypatch.setattr(core, "create_transcription_provider", lambda _: speech)
    manager = core.CompanionManager(app_configuration.load_app_configuration(), app_configuration.UserPreferences())
    try:
        yield manager
    finally:
        # These native child widgets must die while QApplication and the
        # test's temporary Windows profile are both still alive.
        from PySide6.QtCore import QEvent
        manager.lesson_studio.forget()
        manager.lesson_studio.deleteLater()
        application.sendPostedEvents(manager.lesson_studio, QEvent.Type.DeferredDelete)
    assert application is not None


def test_fresh_manager_gates_questions_without_accessing_hardware(isolated_manager):
    manager = isolated_manager
    speech = manager.transcription_provider
    requests = []
    manager.api_key_requested.connect(lambda: requests.append("setup"))
    manager.show_question_composer()
    manager.set_hands_free_enabled(True)
    assert requests == ["setup", "setup"]
    assert not manager.is_hands_free_enabled
    assert not speech.directory.exists()
    assert not manager.key_path.exists()


@pytest.fixture
def simulated_desktop(isolated_manager, monkeypatch):
    """Run the real manager and Qt overlays, replacing external inputs and playback."""
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QImage
    from spooky.ai.pointing_refiner import RefinedPointingTarget
    from spooky.core import companion_manager as core, walkthrough_controller
    from spooky.screen.screen_capture import ScreenCapture
    from spooky.voice.elevenlabs_tts_client import SpeechTiming

    class ImmediateThread:
        def __init__(self, target, args=(), **options):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    runtime = SimpleNamespace(Thread=ImmediateThread, Event=threading.Event)
    monkeypatch.setattr(core, "threading", runtime)
    monkeypatch.setattr(walkthrough_controller, "threading", runtime)
    monkeypatch.setattr(walkthrough_controller, "wait_for_screen_to_settle", lambda *args: True)
    monkeypatch.setattr(core, "foreground_window_handle", lambda: 0)
    monkeypatch.setattr(core, "read_foreground_process_name_and_title", lambda: ("brave.exe", "Instagram - Brave"))
    monkeypatch.setattr(core, "local_reply_prompt", lambda prompt: prompt)
    monkeypatch.setattr(core, "is_default_speaker_silent", lambda: False)
    monkeypatch.setattr(core, "refine_pointing_target", lambda capture, position, *args: RefinedPointingTarget(position, "test"))
    desktop = SimpleNamespace(manager=isolated_manager, requests=[], replies=[], speech=[])
    manager = desktop.manager
    manager.main_thread_invoker.run_later = lambda callback: callback()
    manager.walkthrough_controller.click_watcher.start = MagicMock()
    manager.walkthrough_controller.click_watcher.stop = MagicMock()
    manager.claude_vision_client.anthropic_client = MagicMock()
    manager.screen_change_watcher.start_watching = MagicMock()
    manager.screen_change_watcher.stop_watching = MagicMock()
    manager._insert_text_into_front_app = MagicMock()
    manager.action_center.handle_reply_actions = MagicMock()
    manager.elevenlabs_tts_client = MagicMock(is_playing=False)

    def capture(**options):
        return [ScreenCapture(
            str(len(desktop.requests)).encode(), "primary focus", True, QRect(0, 0, 1280, 720), 1280, 720,
            QImage(1280, 720, QImage.Format.Format_RGB32), 1.0
        )]

    def stream(**request):
        desktop.requests.append(request)
        reply = desktop.replies.pop(0)
        for index in range(0, len(reply), 7):
            request["on_text_chunk"](reply[:index])
        request["on_text_chunk"](reply)
        return reply

    def play(text, callback):
        desktop.speech.append(text)
        callback(SpeechTiming(core.time.monotonic(), 2, len(text), ()))

    monkeypatch.setattr(core, "capture_all_screens_as_jpeg", capture)
    manager.claude_vision_client.analyze_images_streaming = stream
    manager.elevenlabs_tts_client.start_streaming_speech.return_value.add_piece.side_effect = play
    yield desktop
    manager.walkthrough_controller.stop(announce=False)
    manager.drawing_board.clear_now()
    manager.buddy_overlay_window.hide_immediately()
    manager.voice_status_pill.hide()


def test_instagram_requests_guidance_from_typed_question_to_verified_inbox(simulated_desktop):
    desktop = simulated_desktop
    manager = desktop.manager
    controller = manager.walkthrough_controller
    desktop.replies.extend([
        'Open Messages on the left. [POINT:50,90:Messages] '
        '<step>{"goal":"Find message requests","instruction":"Open Messages","target":"Messages"}</step>',
        'Click Requests above your conversations. [POINT:400,100:Requests] <step>{broken</step>',
        'You have reached the requests inbox. It is empty. [POINT:none] <step>{"done":true}</step>',
    ])
    manager._handle_typed_question("Show me message requests in Instagram")
    assert controller.is_waiting_for_action and controller.target.label == "Messages"
    assert manager.voice_status_pill.is_guiding
    assert manager.drawing_board.target_marker_box is not None
    controller._judge_click(700, 500, [], controller.ledger.current_step, controller.target)
    assert len(desktop.requests) == 1
    controller._judge_click(50, 90, [], controller.ledger.current_step, controller.target)
    assert controller.is_waiting_for_action and controller.target.label == "Requests"
    assert "Find message requests" in desktop.requests[1]["user_prompt"]
    controller._judge_click(400, 100, [], controller.ledger.current_step, controller.target)
    assert controller.ledger.is_finished and not controller.is_active
    assert not manager.voice_status_pill.is_guiding
    assert manager.drawing_board.target_marker_box is None
    assert [request["labeled_images"][0].image_bytes for request in desktop.requests] == [b"0", b"1", b"2"]
    assert all(not request["allow_web_search"] for request in desktop.requests)
    assert all(not request["conversation_history"] for request in desktop.requests[1:])
    assert all("<step>" not in text and "[POINT" not in text for text in desktop.speech)


def test_targetless_guidance_waits_for_page_change_and_blocks_actions(simulated_desktop):
    desktop = simulated_desktop
    manager = desktop.manager
    desktop.replies.extend([
        'Press Control L. [POINT:none] <step>{"kind":"type","instruction":"Focus address bar"}</step>',
        'Sign in privately, then say continue. [POINT:none] <step>{"pause":true}</step>'
        '<write>unwanted</write><do>{"action":"volume","target":"mute"}</do>',
    ])
    manager._answer_question("Guide me through the settings", 0)
    assert manager.walkthrough_controller.is_waiting_for_action
    manager.screen_change_watcher.stop_watching.assert_not_called()
    manager._handle_page_changed("new page")
    assert len(desktop.requests) == 2
    assert not manager.walkthrough_controller.is_active
    assert manager.walkthrough_controller.has_resumable_walkthrough()
    manager._insert_text_into_front_app.assert_not_called()
    manager.action_center.handle_reply_actions.assert_not_called()


def test_streamed_whiteboard_is_separate_from_transcripts_and_clicks(simulated_desktop):
    desktop = simulated_desktop
    manager = desktop.manager
    desktop.replies.append(
        '<draw>{"shape":"work","text":"2x + 3 = 11"}</draw> First subtract three from both sides of the equation. '
        '<draw>{"shape":"work","text":"2x = 8"}</draw> Divide by two. '
        '<draw>{"shape":"work","text":"x = 4"}</draw> That gives four. [POINT:none] '
        '<step>{"instruction":"click here"}</step>'
    )
    manager._answer_question("Teach me to solve 2x + 3 = 11 step by step", 0)
    assert not manager.walkthrough_controller.is_active and not manager.are_captions_enabled
    assert [drawing.text for drawing in manager.drawing_board.planned_drawings] == ["2x + 3 = 11", "2x = 8", "x = 4"]
    assert all("<" not in spoken and "[POINT" not in spoken for spoken in desktop.speech)
    assert "Teach visually" in desktop.requests[0]["system_prompt"]


def test_both_voice_shortcuts_request_speech_setup_without_recording(isolated_manager):
    from spooky.voice.push_to_talk_shortcut_monitor import ShortcutTransition

    manager = isolated_manager
    manager.claude_vision_client.anthropic_client = MagicMock()
    manager.microphone_capture = MagicMock()
    manager.analytics = MagicMock()
    events = []
    manager.api_key_requested.connect(lambda: events.append("key"))
    manager.voice_setup_requested.connect(lambda: events.append("speech"))
    manager._handle_shortcut_transition(ShortcutTransition.PRESSED)
    manager._handle_shortcut_transition(ShortcutTransition.RELEASED)
    manager.toggle_hands_free_mode()
    assert events == ["speech", "speech"]
    assert not manager.is_push_to_talk_held and not manager.is_hands_free_enabled
    manager.microphone_capture.start.assert_not_called()
    manager.analytics.track_push_to_talk_released.assert_not_called()


def test_windowless_download_works_without_a_console(tmp_path, monkeypatch):
    from spooky.voice.transcription.local_whisper_provider import MODEL_FILES

    provider = LocalWhisperProvider(tmp_path / "model")
    progress = MagicMock()

    def download(**kwargs):
        assert progress.disable_progress_bars.called
        assert kwargs["token"] is False
        provider.directory.mkdir()
        for name in MODEL_FILES:
            (provider.directory / name).write_bytes(b"local fixture")

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=download))
    monkeypatch.setitem(sys.modules, "huggingface_hub.utils", progress)
    monkeypatch.setattr(provider, "_load", lambda: object())
    monkeypatch.setattr(sys, "stderr", None)
    provider.install()
    assert provider.is_installed


def test_reply_text_is_opt_in_even_when_queued_or_no_voice(isolated_manager):
    from spooky.core.response_timing import ResponseTiming
    from spooky.voice.elevenlabs_tts_client import SpeechTiming

    manager = isolated_manager
    manager.captions_window.show_piece = MagicMock()
    manager.captions_window.clear = MagicMock()
    manager.buddy_overlay_window.show_short_message = MagicMock()
    response = ResponseTiming(None, None, 1)
    audible = SpeechTiming(1, 2, 7, ())
    silent = SpeechTiming(1, 2, 7, (), caption_only=True)
    event = threading.Event()
    assert not manager.are_captions_enabled
    for timing in (audible, silent, silent):
        manager._show_caption(event, "private", timing, response)
    manager.captions_window.show_piece.assert_not_called()
    assert response.first_caption_time is None
    manager.buddy_overlay_window.show_short_message.assert_called_once()
    assert "private" not in str(manager.buddy_overlay_window.show_short_message.call_args)
    manager.set_captions_enabled(True)
    assert app_configuration.UserPreferences().are_captions_enabled
    manager._show_caption(event, "allowed", silent, response)
    manager.captions_window.show_piece.assert_called_once_with("allowed", silent)
    manager.set_captions_enabled(False)
    manager.captions_window.clear.assert_called_once()
    manager._show_caption(event, "queued", audible, response)
    manager.set_captions_enabled(True)
    event.set()
    manager._show_caption(event, "cancelled", audible, response)
    assert manager.captions_window.show_piece.call_count == 1


def test_public_build_exposes_transcript_switch(isolated_manager, monkeypatch):
    manager = isolated_manager
    manager.claude_vision_client.anthropic_client = MagicMock()
    assert not manager.app_configuration.elevenlabs_api_key
    monkeypatch.setattr(panel, "list_microphone_names", lambda: [])
    monkeypatch.setattr(panel, "has_microphone_permission", lambda: True)
    monkeypatch.setattr(panel, "can_start_with_windows", lambda: False)
    window = panel.CompanionPanelWindow(manager)
    window._show_settings(True)
    switches = [box for box in window.findChildren(QCheckBox) if "transcript" in box.text().lower()]
    assert len(switches) == 1 and not switches[0].isChecked()
    switches[0].click()
    assert manager.are_captions_enabled
    window.mic_result = "Heard (en) private"
    switches[0].click()
    assert not manager.are_captions_enabled and not window.mic_result
    window.close()


@pytest.mark.parametrize("level, transcript, enabled, expected", [
    (0.002, "यह क्या है", True, "Heard (hi) · यह क्या है"),
    (0.002, "private", False, "Speech recognized"),
    (0.0, "", False, "Almost no microphone signal"),
    (0.01, "", False, "Sound detected"),
])
def test_mic_preview_stays_local(isolated_manager, monkeypatch, level, transcript, enabled, expected):
    manager = isolated_manager
    manager.set_captions_enabled(enabled)
    monkeypatch.setattr(LocalWhisperProvider, "is_installed", property(lambda _: True))
    manager.microphone_capture = MagicMock()
    manager._answer_question = MagicMock()
    manager._warm_up_connections = MagicMock()
    manager.main_thread_invoker.run_later = lambda operation: operation()
    check = MagicMock(language="hi")
    create = MagicMock(return_value=check)
    manager.transcription_provider.create_session = create
    messages = []
    manager.microphone_check_changed.connect(messages.append)
    manager.test_microphone()
    assert manager.microphone_check_timer.isActive()
    manager._handle_microphone_chunk(b"sample", 0, level)
    check.append_audio_chunk.assert_called_once_with(b"sample")
    manager._finish_microphone_check()
    manager.microphone_capture.stop.assert_called_once()
    check.request_final_transcript.assert_called_once()
    create.call_args.args[2](transcript)
    assert expected in messages[-1]
    assert "private" not in messages[-1]
    assert manager.microphone_check is None and not manager.microphone_check_timer.isActive()
    manager._answer_question.assert_not_called()
    manager._warm_up_connections.assert_not_called()


def test_mic_preview_skips_cloud_and_ignores_cancelled_results(isolated_manager, monkeypatch):
    manager = isolated_manager
    monkeypatch.setattr(LocalWhisperProvider, "is_installed", property(lambda _: True))
    manager.microphone_capture = MagicMock()
    manager.main_thread_invoker.run_later = lambda operation: operation()
    provider = manager.transcription_provider
    manager.transcription_provider = MagicMock()
    manager.test_microphone()
    manager.transcription_provider.create_session.assert_not_called()
    manager.microphone_capture.start.assert_not_called()
    manager.transcription_provider = provider
    provider.create_session = MagicMock()
    messages = []
    manager.microphone_check_changed.connect(messages.append)
    manager.test_microphone()
    manager.cancel_microphone_check()
    provider.create_session.return_value.cancel.assert_called_once()
    provider.create_session.call_args.args[2]("discard this")
    assert messages[-1] == ""
    assert manager.microphone_check is None and not manager.microphone_check_timer.isActive()


def test_installer_settings_allow_public_links_only(tmp_path):
    from scripts.build_steps import bake_settings, BuildStepError
    import json

    settings, output = tmp_path / "release.env", tmp_path / "build_settings.json"
    settings.write_text("ANTHROPIC_API_KEY=sk-ant-fake")
    with pytest.raises(BuildStepError):
        bake_settings(settings, output)
    assert not output.exists()
    settings.write_text("SPOOKY_FEEDBACK_URL=https://example.org")
    bake_settings(settings, output)
    assert json.loads(output.read_text()) == {"SPOOKY_FEEDBACK_URL": "https://example.org"}

def test_caption_only_response_is_not_reported_as_audio(monkeypatch):
    from spooky.core.response_timing import ResponseTiming

    monkeypatch.setattr(local_speech, "_render", lambda *args: None)
    caption = local_speech.synthesize_locally("नमस्ते", "hi", 1.0)
    assert caption.timing_from(11.0).caption_only
    timer = ResponseTiming(question_finished_time=10.0, transcript_ready_time=10.5, response_start_time=10.5)
    assert timer.note_first_caption(11.0) == 1.0
    assert timer.note_first_caption(12.0) is None and timer.first_audio_time is None
    monkeypatch.setattr(local_speech, "_render", lambda *args: np.zeros(16000, dtype=np.int16))
    assert not local_speech.synthesize_locally("Hello", "en", 1.0).timing_from(12.0).caption_only


def test_failed_requests_have_actionable_messages_without_provider_details():
    import anthropic
    import httpx

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    for error_type, status, expected in (
        (anthropic.AuthenticationError, 401, "API key"),
        (anthropic.RateLimitError, 429, "rate limit"),
        (anthropic.PermissionDeniedError, 403, "permissions"),
        (anthropic.BadRequestError, 400, "balance"),
        (anthropic.NotFoundError, 404, "model"),
    ):
        error = error_type("credit balance rejected private request data",
                           response=httpx.Response(status, request=request), body=None)
        advice = api_key.request_error_message(error)
        assert expected in advice and "private request" not in advice


def test_wake_retry_is_opt_in_and_local_only(isolated_manager, monkeypatch):
    manager = isolated_manager
    queued = MagicMock()
    monkeypatch.setattr(manager.main_thread_invoker, "run_later", queued)
    manager._queue_local_wake_check(b"room")
    queued.assert_not_called()
    provider = manager.transcription_provider
    manager.user_preferences.retry_missed_wake = True
    manager.transcription_provider = MagicMock()
    manager._queue_local_wake_check(b"room")
    queued.assert_not_called()
    manager.transcription_provider = provider
    manager._queue_local_wake_check(b"room")
    queued.assert_called_once()


def test_guidance_handles_typing_then_enter_without_ever_sending_keys(simulated_desktop):
    desktop = simulated_desktop
    manager = desktop.manager
    desktop.replies.extend([
        'Type budget and press Enter. [POINT:none] <step>{bad</step>',
        'Press Enter. [POINT:none] <step>{"kind":"enter","instruction":"Press Enter"}</step>',
        'Your budget is open. [POINT:none] <step>{"done":true}</step>',
    ])
    manager._handle_typed_question("I can't find my budget in this app")
    assert manager.walkthrough_controller.ledger.current_step.kind == "type"
    assert "Type budget" in manager.voice_status_pill.status_text
    manager.walkthrough_controller._handle_enter_key()
    assert "Press Enter" in manager.voice_status_pill.status_text
    manager.walkthrough_controller._handle_enter_key()
    assert manager.walkthrough_controller.ledger.is_finished
    assert not manager.voice_status_pill.is_guiding
    assert [request["labeled_images"][0].image_bytes for request in desktop.requests] == [b"0", b"1", b"2"]
    manager._insert_text_into_front_app.assert_not_called()


def test_lesson_interrupts_guidance_then_respects_opt_out(simulated_desktop):
    desktop = simulated_desktop
    manager = desktop.manager
    desktop.replies.extend([
        'Open settings. [POINT:52,90:Settings] <step>{"instruction":"Open settings"}</step>',
        '<draw>{"shape":"work","text":"x = 2"}</draw> Two. [POINT:none]',
        'Another example. [POINT:none]',
        '<draw>{"shape":"work","text":"ignore"}</draw> Just words. [POINT:24,30:menu] '
        '<step>{"instruction":"Click here"}</step><write>never</write>',
    ])
    manager._handle_typed_question("Show me my settings")
    manager._handle_typed_question("Teach me algebra")
    assert not manager.walkthrough_controller.is_active
    assert manager.walkthrough_controller.has_resumable_walkthrough()
    manager._handle_typed_question("Another example")
    assert "Teach visually" in desktop.requests[-1]["system_prompt"]
    manager._handle_typed_question("Just tell me the answer")
    assert not manager.drawing_board.has_drawings
    assert not manager.walkthrough_controller.is_active
    manager._insert_text_into_front_app.assert_not_called()


def test_reference_is_only_sent_on_the_explicit_turn(simulated_desktop, monkeypatch):
    from spooky.ai.diagram_reference import DiagramReference
    from spooky.core import companion_manager
    desktop = simulated_desktop
    fetch = MagicMock(return_value=DiagramReference("File:Cycle.png", "CC0", b"reference"))
    monkeypatch.setattr(companion_manager, "fetch_diagram", fetch)
    desktop.replies.extend([
        '<draw>{"shape":"reference"}</draw> Look at the cycle. [POINT:none]',
        '<draw>{"shape":"work","text":"Evaporation"}</draw> Water turns to vapour. [POINT:none]',
    ])
    desktop.manager._handle_typed_question("Fetch an online diagram of the water cycle")
    assert desktop.manager.drawing_board.planned_drawings[0].kind == "reference"
    assert desktop.requests[0]["labeled_images"][-1].image_bytes == b"reference"
    assert len(desktop.manager.conversation_history[-1].screenshot_images) == 1
    desktop.manager._handle_typed_question("Explain evaporation")
    assert len(desktop.requests[1]["labeled_images"]) == 1 and fetch.call_count == 1
    assert all("<draw>" not in piece for piece in desktop.speech)


def test_claude_can_identify_a_lesson_in_an_ambiguous_app_request(simulated_desktop):
    desktop = simulated_desktop
    manager = desktop.manager
    desktop.replies.append(
        '<draw>{"shape":"work","text":"Mean = sum / count"}</draw> Start with the sum. [POINT:none] '
        '<step>{"instruction":"Open the menu"}</step><write>no</write>'
    )
    manager._handle_typed_question("How do I use averages?")
    assert manager.drawing_board.planned_drawings[0].text == "Mean = sum / count"
    assert not manager.walkthrough_controller.is_active
    manager._insert_text_into_front_app.assert_not_called()


def test_switch_from_unknown_desktop_to_browser_popup_and_verify(simulated_desktop, monkeypatch):
    from spooky.core import companion_manager
    desktop = simulated_desktop
    manager = desktop.manager
    controller = manager.walkthrough_controller
    foreground = MagicMock(return_value=("draftlab.exe", "Draft Lab"))
    monkeypatch.setattr(companion_manager, "read_foreground_process_name_and_title", foreground)
    desktop.replies.extend([
        'Click Tools. [POINT:90,52:Tools] <step>{"goal":"Bevel edge","instruction":"Click Tools"}</step>',
        'Open Extensions. [POINT:700,55:Extensions] '
        '<step>{"goal":"Pin Notes","instruction":"Open Extensions"}</step>',
        'Click the pin beside Notes. [POINT:688,120:Pin] '
        '<step>{"instruction":"Pin Notes","expect":"Notes on the toolbar"}</step>',
        'Notes is now on the toolbar. [POINT:none] <step>{"done":true}</step>',
    ])
    manager._handle_typed_question("How do I bevel an edge in Draft Lab?")
    first_task = controller.ledger.task_id
    foreground.return_value = ("skyview.exe", "Current page - Skyview")
    manager._handle_typed_question("Instead show me how to pin the Notes extension")
    assert controller.ledger.task_id != first_task and controller.ledger.goal == "Pin Notes"
    controller._judge_click(700, 55, [], controller.ledger.current_step, controller.target)
    assert controller.target.label == "Pin" and controller.is_waiting_for_action
    assert "Bevel edge" not in desktop.requests[-1]["user_prompt"]
    controller._judge_click(688, 120, [], controller.ledger.current_step, controller.target)
    assert controller.ledger.is_finished and not controller.is_active
    assert [request["labeled_images"][0].image_bytes for request in desktop.requests] == [b"0", b"1", b"2", b"3"]
    assert all(not request["allow_web_search"] for request in desktop.requests)
    manager._insert_text_into_front_app.assert_not_called()
    manager.action_center.handle_reply_actions.assert_not_called()


def test_streamed_3d_uses_lesson_clock_and_never_acts(simulated_desktop):
    desktop = simulated_desktop
    manager = desktop.manager
    desktop.replies.append(
        '<draw>{"shape":"model","preset":"turbojet"}</draw> Air enters at the front of the engine. '
        '<draw>{"shape":"focus","part":"Turbine"}</draw> Gas turns the turbine. '
        '<draw>{"shape":"work","text":"Gas drives the shaft","ink":"teal"}</draw> Follow the shaft. '
        '[POINT:none] <step>{"instruction":"Click Tools"}</step><write>bad</write>'
    )
    studio = manager.lesson_studio
    try:
        manager._handle_typed_question("Explain a jet engine in 3D")
        assert "rotatable 3D" in desktop.requests[0]["system_prompt"]
        assert studio.isVisible() and [entry.kind for entry in studio.entries] == ["model", "focus", "work"]
        assert studio.entries[0].model.index_of("Turbine") >= 0
        assert studio.entries[-1].ink == "teal"
        assert not manager.drawing_board.has_drawings
        assert not manager.walkthrough_controller.is_active
        assert all("<draw>" not in piece and "preset" not in piece for piece in desktop.speech)
        manager._insert_text_into_front_app.assert_not_called()
        manager.action_center.handle_reply_actions.assert_not_called()
        manager._handle_typed_question("Replay last lesson")
        assert studio.isVisible() and len(desktop.requests) == 1
        manager.forget_everything_remembered()
        assert not studio.entries and not studio.isVisible()
    finally:
        studio.forget()


def test_guidance_ignores_unsolicited_3d_and_2d_only_respects_opt_out(simulated_desktop):
    desktop = simulated_desktop
    manager = desktop.manager
    desktop.replies.extend([
        '<draw>{"shape":"model","preset":"water"}</draw> Click here. [POINT:30,40:Tools] '
        '<step>{"instruction":"Click Tools"}</step>',
        '<draw>{"shape":"model","preset":"water"}</draw> Water is polar. [POINT:none]',
    ])
    manager._handle_typed_question("Where is the Tools menu?")
    assert manager.walkthrough_controller.is_active and not manager.lesson_studio.entries
    manager._handle_typed_question("Explain water without 3D")
    assert not manager.lesson_studio.isVisible()
    assert all(entry.kind != "model" for entry in manager.lesson_studio.entries)


def test_known_model_recovers_when_first_draw_tag_is_malformed(simulated_desktop):
    desktop = simulated_desktop
    studio = desktop.manager.lesson_studio
    desktop.replies.append(
        '<draw>{bad json}</draw><draw>{"shape":"focus","part":"Oxygen"}</draw> '
        'Oxygen pulls electrons closer to itself. [POINT:none]'
    )
    try:
        desktop.manager._handle_typed_question("Show a water molecule in 3D")
        assert studio.entries[0].model.title == "Water molecule"
        assert studio.entries[1].text == "Oxygen"
        assert len(desktop.requests) == 1
    finally:
        studio.forget()
