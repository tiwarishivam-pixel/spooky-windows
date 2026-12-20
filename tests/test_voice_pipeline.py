import dataclasses
import io
import json
import wave

from pynput import keyboard

from spooky.core.app_configuration import AppConfiguration, ConfigurationError, parse_push_to_talk_modifier_keys
from spooky.voice.push_to_talk_shortcut_monitor import PushToTalkShortcutMonitor, ShortcutTransition
from spooky.voice.transcription.assemblyai_streaming_provider import AssemblyAIStreamingTranscriptionSession
from spooky.voice.transcription.openai_upload_provider import build_wav_file_bytes
from spooky.voice.transcription.transcription_provider import create_transcription_provider

BASE_CONFIGURATION = AppConfiguration(
    anthropic_api_key="test",
    assemblyai_api_key=None,
    elevenlabs_api_key="test",
    elevenlabs_voice_id="voice",
    claude_effort="low",
    push_to_talk_modifier_keys=("ctrl", "alt"),
    preferred_transcription_provider="assemblyai",
    openai_api_key=None,
    openai_transcription_model="gpt-4o-transcribe",
    onboarding_music_file_path=None,
    feedback_url=None,
    posthog_api_key=None,
    posthog_host="https://us.i.posthog.com",
)


# MARK: - Push-to-talk shortcut


def make_shortcut_monitor():
    recorded_transitions = []
    monitor = PushToTalkShortcutMonitor(("ctrl", "alt"), recorded_transitions.append)
    return monitor, recorded_transitions


def test_third_ctrl_press_after_400ms_takes_priority_over_the_text_box(monkeypatch):
    from spooky.voice import push_to_talk_shortcut_monitor as shortcuts
    from unittest.mock import Mock

    events = []
    monitor = PushToTalkShortcutMonitor(
        ("ctrl", "alt"), events.append, lambda: events.append("voice"), lambda: events.append("text")
    )
    clock = Mock()
    monkeypatch.setattr(shortcuts, "time", clock)
    timer = Mock()
    monkeypatch.setattr(shortcuts, "threading", Mock(Timer=timer))
    for start in (0.0, 0.25):
        clock.monotonic.return_value = start
        monitor._handle_key_press(keyboard.Key.ctrl_l)
        clock.monotonic.return_value = start + 0.05
        monitor._handle_key_release(keyboard.Key.ctrl_l)
    delay, callback = timer.call_args.args
    args = timer.call_args.kwargs["args"]
    if delay < 0.4:
        callback(*args)
    clock.monotonic.return_value = 0.7
    monitor._handle_key_press(keyboard.Key.ctrl_l)
    clock.monotonic.return_value = 0.78
    monitor._handle_key_release(keyboard.Key.ctrl_l)
    if delay >= 0.4:
        callback(*args)
    assert events == ["voice"]


def test_holding_both_keys_presses_and_letting_go_releases():
    monitor, recorded_transitions = make_shortcut_monitor()
    monitor._handle_key_press(keyboard.Key.ctrl_l)
    assert recorded_transitions == []
    monitor._handle_key_press(keyboard.Key.alt_l)
    # Key repeat while held must not fire a second press.
    monitor._handle_key_press(keyboard.Key.alt_l)
    monitor._handle_key_release(keyboard.Key.alt_l)
    assert recorded_transitions == [ShortcutTransition.PRESSED, ShortcutTransition.RELEASED]


def test_another_key_while_holding_cancels():
    monitor, recorded_transitions = make_shortcut_monitor()
    monitor._handle_key_press(keyboard.Key.ctrl_r)
    monitor._handle_key_press(keyboard.Key.alt_r)
    monitor._handle_key_press(keyboard.KeyCode.from_char("t"))
    monitor._handle_key_release(keyboard.Key.alt_r)
    assert recorded_transitions == [ShortcutTransition.PRESSED, ShortcutTransition.CANCELLED]


def test_shortcut_setting_is_validated():
    assert parse_push_to_talk_modifier_keys("Ctrl + Shift") == ("ctrl", "shift")
    for invalid_shortcut in ("ctrl", "ctrl+a", ""):
        try:
            parse_push_to_talk_modifier_keys(invalid_shortcut)
        except ConfigurationError:
            continue
        raise AssertionError(f"{invalid_shortcut!r} should be rejected")


# MARK: - Transcription


def test_assemblyai_turns_are_merged_and_formatted_turns_win():
    final_transcripts = []
    session = AssemblyAIStreamingTranscriptionSession(
        BASE_CONFIGURATION, [], lambda text: None, final_transcripts.append, lambda error: None
    )
    for turn_message in [
        {"type": "Turn", "turn_order": 0, "transcript": "how do i", "end_of_turn": False},
        {"type": "Turn", "turn_order": 0, "transcript": "How do I commit?", "end_of_turn": True, "turn_is_formatted": True},
        {"type": "Turn", "turn_order": 0, "transcript": "how do i commit", "end_of_turn": True, "turn_is_formatted": False},
        {"type": "Turn", "turn_order": 1, "transcript": "in vs code", "end_of_turn": False},
    ]:
        session._handle_incoming_text_message(json.dumps(turn_message))
    assert session._best_available_transcript_text() == "How do I commit? in vs code"


def test_wav_file_has_16khz_mono_pcm16_header():
    one_second_of_silence = b"\x00\x00" * 16_000
    with wave.open(io.BytesIO(build_wav_file_bytes(one_second_of_silence))) as wav_reader:
        assert (wav_reader.getnchannels(), wav_reader.getsampwidth(), wav_reader.getframerate()) == (1, 2, 16_000)
        assert wav_reader.getnframes() == 16_000


def test_provider_factory_falls_back_in_the_original_order():
    assert create_transcription_provider(
        dataclasses.replace(BASE_CONFIGURATION, assemblyai_api_key="key")
    ).display_name == "AssemblyAI"
    assert create_transcription_provider(
        dataclasses.replace(BASE_CONFIGURATION, openai_api_key="key")
    ).display_name == "OpenAI"
    assert create_transcription_provider(BASE_CONFIGURATION).display_name == "Windows Speech"
