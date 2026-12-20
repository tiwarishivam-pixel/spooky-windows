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
    yield manager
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
