from unittest.mock import MagicMock

import numpy
import pytest

import spooky.core.app_configuration as app_configuration_module
import spooky.core.companion_manager as companion_manager_module
from spooky.core.app_configuration import UserPreferences
from spooky.core.companion_manager import CompanionManager, _is_only_filler_words
from spooky.voice.hands_free_listener import (
    CHUNKS_BEFORE_TALK_OVER_ONSET,
    CHUNKS_BEFORE_WAKE_WORD_TO_SEND,
    WAIT_FOR_QUESTION_CHUNK_COUNT,
    HandsFreeListener,
    ListeningStage,
)
from spooky.voice.playback_reference import REFERENCE_SAMPLE_RATE, PlaybackReference, resample_to_reference_rate
from spooky.voice.push_to_talk_shortcut_monitor import TripleTapDetector
from spooky.voice.speech_turn_detector import (
    CHUNKS_IN_A_ROW_TO_DUCK,
    MAXIMUM_SPOKEN_TO_TURN_SECONDS,
    SpeechTurnDetector,
    TurnEvent,
)

CHUNK_SAMPLES = 800  # 50 ms at 16 kHz


def voice_like_chunks(seconds: float, level: float = 0.05) -> list[bytes]:
    """A buzzy harmonic tone with syllable-like loudness changes: what a voice looks like to the detector."""
    sample_times = numpy.arange(int(seconds * REFERENCE_SAMPLE_RATE)) / REFERENCE_SAMPLE_RATE
    harmonics = sum(numpy.sin(2 * numpy.pi * 140 * harmonic * sample_times) / harmonic for harmonic in range(1, 20))
    syllables = 0.6 + 0.4 * numpy.sin(2 * numpy.pi * 4 * sample_times)
    signal = harmonics * syllables
    signal *= level / numpy.sqrt(numpy.mean(signal**2))
    return _as_chunks(signal)


def silent_chunks(seconds: float) -> list[bytes]:
    noise = numpy.random.default_rng(3).normal(0, 0.0008, int(seconds * REFERENCE_SAMPLE_RATE))
    return _as_chunks(noise)


def _as_chunks(signal: numpy.ndarray) -> list[bytes]:
    pcm16 = numpy.clip(signal * 32768, -32768, 32767).astype(numpy.int16)
    return [pcm16[start : start + CHUNK_SAMPLES].tobytes() for start in range(0, len(pcm16) - CHUNK_SAMPLES + 1, CHUNK_SAMPLES)]


def chunk_level(chunk: bytes) -> float:
    samples = numpy.frombuffer(chunk, dtype=numpy.int16).astype(numpy.float32) / 32768
    return float(numpy.sqrt(numpy.mean(samples**2)))


# MARK: Playback reference


def test_reference_returns_what_was_playing_in_the_window():
    playback_reference = PlaybackReference()
    clip = numpy.arange(REFERENCE_SAMPLE_RATE, dtype=numpy.int16)
    playback_reference.add_played_clip(10.0, clip, REFERENCE_SAMPLE_RATE)
    assert numpy.array_equal(playback_reference.samples_for(10.5, 160), clip[8000:8160])
    straddling_the_start = playback_reference.samples_for(10.0 - 160 / REFERENCE_SAMPLE_RATE, 320)
    assert not straddling_the_start[:160].any() and numpy.array_equal(straddling_the_start[160:], clip[:160])
    assert playback_reference.is_playing_during(10.9, 11.1)
    assert not playback_reference.is_playing_during(11.1, 11.2)


def test_cut_off_playback_no_longer_counts():
    playback_reference = PlaybackReference()
    playback_reference.add_played_clip(10.0, numpy.full(REFERENCE_SAMPLE_RATE, 1000, dtype=numpy.int16), REFERENCE_SAMPLE_RATE)
    playback_reference.stop_playback_at(10.25)
    assert playback_reference.is_playing_during(10.2, 10.24)
    assert not playback_reference.is_playing_during(10.3, 10.5)
    assert not playback_reference.samples_for(10.3, 160).any()


def test_speech_audio_is_resampled_to_the_microphone_rate():
    one_second_at_22050 = numpy.zeros(22050, dtype=numpy.int16)
    assert len(resample_to_reference_rate(one_second_at_22050, 22050)) == REFERENCE_SAMPLE_RATE


# MARK: Speech turn detector


def test_voice_starts_a_turn_quickly_and_silence_ends_it():
    detector = SpeechTurnDetector(turn_end_silence_seconds=0.8)
    events = []
    for chunk_index, chunk in enumerate(silent_chunks(1.0) + voice_like_chunks(1.5) + silent_chunks(1.5)):
        turn_event = detector.process_chunk(chunk)
        if turn_event:
            events.append((turn_event, chunk_index * 0.05))
    (started, start_time), (ended, end_time) = events
    assert started == TurnEvent.SPEECH_STARTED and 1.0 < start_time <= 1.35
    assert ended == TurnEvent.TURN_ENDED and 2.5 + 0.75 <= end_time <= 2.5 + 0.9


def test_a_very_quiet_microphone_is_still_heard():
    # Like an Intel Smart Sound array at a low input volume: silence gated to zero, speech around 0.0012.
    detector = SpeechTurnDetector()
    gated_silence = [bytes(CHUNK_SAMPLES * 2)] * 40
    events = [detector.process_chunk(chunk) for chunk in gated_silence + voice_like_chunks(1.0, level=0.0012)]
    assert TurnEvent.SPEECH_STARTED in events

def test_a_loud_hum_is_not_a_voice():
    detector = SpeechTurnDetector()
    sample_times = numpy.arange(3 * REFERENCE_SAMPLE_RATE) / REFERENCE_SAMPLE_RATE
    hum_chunks = _as_chunks(0.1 * numpy.sin(2 * numpy.pi * 50 * sample_times))
    assert all(detector.process_chunk(chunk) is None for chunk in hum_chunks)


def test_while_spooky_talks_only_sound_that_survives_echo_cancelling_counts():
    echo_detector = SpeechTurnDetector()
    # Loud before cancelling, quiet after: Spooky's echo being removed.
    for chunk in voice_like_chunks(3.0, level=0.01):
        assert echo_detector.process_chunk(chunk, True, level_before_echo_cancelling=chunk_level(chunk) * 10) is None

    user_detector = SpeechTurnDetector()
    events = [
        user_detector.process_chunk(chunk, True, level_before_echo_cancelling=chunk_level(chunk) * 1.5)
        for chunk in voice_like_chunks(1.0)
    ]
    assert TurnEvent.SPEECH_STARTED in events
    assert events.index(TurnEvent.SPEECH_STARTED) * 0.05 <= 0.2


def test_a_fainter_hint_of_the_user_over_spooky_ducks_it_but_starts_no_turn():
    # 15 dB lost to cancelling: too much to be sure it's the user, enough to turn Spooky down.
    detector = SpeechTurnDetector()
    events = []
    for chunk in voice_like_chunks(1.0):
        events.append(detector.process_chunk(chunk, True, level_before_echo_cancelling=chunk_level(chunk) * 5.6))
    assert detector.is_someone_talking_over_spooky
    assert TurnEvent.SPEECH_STARTED not in events


# MARK: Hands-free listener


class FakeWakeWordSpotter:
    """Hears "hey spooky" in the Nth chunk it is given after a reset (never, if None)."""

    def __init__(self, hears_at_chunk_number: int | None, is_ready: bool = True) -> None:
        self.hears_at_chunk_number = hears_at_chunk_number
        self.is_ready = is_ready
        self.chunks_since_reset = 0

    def reset(self, speech_level_hint: float = 0.0) -> None:
        self.chunks_since_reset = 0

    def accept_chunk(self, pcm16_audio_bytes: bytes) -> bool:
        self.chunks_since_reset += 1
        return self.chunks_since_reset == self.hears_at_chunk_number


def make_listener(wake_word_spotter):
    events = {"wake_word_heard": 0, "turn_ended": 0}
    listener = HandsFreeListener(
        wake_word_spotter=wake_word_spotter,
        on_wake_word_heard=lambda: events.__setitem__("wake_word_heard", events["wake_word_heard"] + 1),
        on_turn_ended=lambda: events.__setitem__("turn_ended", events["turn_ended"] + 1),
        turn_end_silence_seconds=0.7,
    )
    return listener, events


def feed(listener, chunks, is_spooky_audible=False):
    for chunk in chunks:
        listener.process_chunk(chunk, is_spooky_audible, chunk_level(chunk))


def test_talk_without_the_wake_phrase_is_never_sent():
    listener, events = make_listener(FakeWakeWordSpotter(hears_at_chunk_number=None))
    received = []
    feed(listener, silent_chunks(1.0) + voice_like_chunks(3.0))
    assert listener.stage == ListeningStage.CHECKING
    listener.attach_turn_audio_sink(received.append)
    feed(listener, silent_chunks(1.0))
    assert events == {"wake_word_heard": 0, "turn_ended": 0}
    assert received == [] and listener.stage == ListeningStage.WAITING


def test_the_wake_phrase_starts_a_turn_with_the_audio_in_order():
    # Speech is detected after a few chunks; the spotter is then fed the 1.5 s pre-roll plus
    # what follows, and hears the phrase in its 60th chunk, so more than 2.5 s has been kept.
    listener, events = make_listener(FakeWakeWordSpotter(hears_at_chunk_number=60))
    received = []
    all_chunks = silent_chunks(2.0) + voice_like_chunks(3.0)
    wake_chunk_index = None
    for chunk_index, chunk in enumerate(all_chunks):
        feed(listener, [chunk])
        if events["wake_word_heard"] and wake_chunk_index is None:
            wake_chunk_index = chunk_index
            listener.attach_turn_audio_sink(received.append)
    assert events["wake_word_heard"] == 1
    # The 2.5 s up to the wake phrase, then every chunk after it, in order.
    expected = all_chunks[wake_chunk_index + 1 - CHUNKS_BEFORE_WAKE_WORD_TO_SEND :]
    assert received == expected
    feed(listener, silent_chunks(1.0))
    assert events["turn_ended"] == 1 and listener.stage == ListeningStage.WAITING


def test_no_turn_while_the_wake_word_model_is_not_ready():
    listener, events = make_listener(FakeWakeWordSpotter(hears_at_chunk_number=1, is_ready=False))
    feed(listener, voice_like_chunks(2.0))
    assert events["wake_word_heard"] == 0 and listener.stage == ListeningStage.WAITING


def test_ending_the_turn_stops_sending_audio():
    listener, events = make_listener(FakeWakeWordSpotter(hears_at_chunk_number=10))
    received = []
    feed(listener, voice_like_chunks(1.0))
    listener.attach_turn_audio_sink(received.append)
    count_before = len(received)
    assert count_before > 0
    listener.end_turn()
    feed(listener, voice_like_chunks(0.2))
    assert len(received) == count_before


def test_after_a_bare_wake_phrase_spooky_waits_for_the_question():
    # "hey spooky" ... (2 s pause) ... "what time is it": one turn, like Alexa.
    listener, events = make_listener(FakeWakeWordSpotter(hears_at_chunk_number=40))
    feed(listener, silent_chunks(1.0) + voice_like_chunks(1.0))
    assert events["wake_word_heard"] == 1
    feed(listener, silent_chunks(2.0))
    assert events["turn_ended"] == 0 and listener.stage == ListeningStage.IN_TURN
    feed(listener, voice_like_chunks(1.5) + silent_chunks(1.0))
    assert events["turn_ended"] == 1 and listener.stage == ListeningStage.WAITING


def test_a_wake_phrase_with_no_question_gives_up_after_a_while():
    listener, events = make_listener(FakeWakeWordSpotter(hears_at_chunk_number=40))
    feed(listener, silent_chunks(1.0) + voice_like_chunks(1.0))
    feed(listener, silent_chunks(WAIT_FOR_QUESTION_CHUNK_COUNT * 0.05 + 1.0))
    assert events["turn_ended"] == 1 and listener.stage == ListeningStage.WAITING


def test_a_steady_noisy_microphone_stops_counting_as_someone_talking():
    # A raw microphone's constant background, loud enough to pass for a voice at first.
    detector = SpeechTurnDetector(turn_end_silence_seconds=0.7)
    events = [detector.process_chunk(chunk) for chunk in voice_like_chunks(12.0, level=0.02)]
    assert events.count(TurnEvent.SPEECH_STARTED) >= 1
    assert TurnEvent.TURN_ENDED in events
    assert events.index(TurnEvent.TURN_ENDED) * 0.05 < 8
    # Once learned it stays background, and a real voice still stands out from it.
    assert not any(event == TurnEvent.SPEECH_STARTED for event in events[-40:])
    assert TurnEvent.SPEECH_STARTED in [detector.process_chunk(chunk) for chunk in voice_like_chunks(1.0, level=0.3)]


def test_spooky_ducks_as_soon_as_the_user_talks_over_it():
    talked_over_at_chunks = []
    chunk_number = [0]
    listener = HandsFreeListener(
        wake_word_spotter=FakeWakeWordSpotter(hears_at_chunk_number=None),
        on_wake_word_heard=lambda: None,
        on_turn_ended=lambda: None,
        on_talking_over_spooky=lambda: talked_over_at_chunks.append(chunk_number[0]),
    )
    # Spooky's own echo, which the canceller takes 25 to 40 dB out of, never ducks it.
    for chunk in voice_like_chunks(3.0, level=0.01):
        listener.process_chunk(chunk, True, chunk_level(chunk) * 30)
    assert talked_over_at_chunks == []
    # The user's voice survives cancelling: Spooky ducks within its first chunks.
    for chunk_number[0], chunk in enumerate(voice_like_chunks(1.0)):
        listener.process_chunk(chunk, True, chunk_level(chunk) * 1.5)
    assert talked_over_at_chunks and talked_over_at_chunks[0] == CHUNKS_IN_A_ROW_TO_DUCK - 1


class RecordingWakeWordSpotter(FakeWakeWordSpotter):
    def __init__(self, hears_at_chunk_number: int | None) -> None:
        super().__init__(hears_at_chunk_number)
        self.heard_chunks: list[bytes] = []

    def accept_chunk(self, pcm16_audio_bytes: bytes) -> bool:
        self.heard_chunks.append(pcm16_audio_bytes)
        return super().accept_chunk(pcm16_audio_bytes)


def test_over_spooky_the_spotter_hears_the_raw_microphone_and_the_transcriber_the_cleaned_audio():
    wake_word_spotter = RecordingWakeWordSpotter(hears_at_chunk_number=12)
    listener, events = make_listener(wake_word_spotter)
    cleaned_chunks = voice_like_chunks(1.5)
    raw_chunks = voice_like_chunks(1.5, level=0.08)  # the user plus Spooky's (ducked) voice
    received = []
    for cleaned_chunk, raw_chunk in zip(cleaned_chunks, raw_chunks):
        listener.process_chunk(cleaned_chunk, True, chunk_level(cleaned_chunk) * 1.5, raw_chunk)
        if events["wake_word_heard"] and not received:
            listener.attach_turn_audio_sink(received.append)
    assert events["wake_word_heard"] == 1
    assert wake_word_spotter.heard_chunks and set(wake_word_spotter.heard_chunks) <= set(raw_chunks)
    assert received and set(received) <= set(cleaned_chunks)


def test_over_spooky_the_spotter_starts_just_before_the_users_first_word():
    wake_word_spotter = RecordingWakeWordSpotter(hears_at_chunk_number=None)
    listener, _ = make_listener(wake_word_spotter)
    # Spooky talking alone: the canceller removes it, but it's loud in the raw microphone.
    spooky_raw_chunks = voice_like_chunks(1.5, level=0.05)
    for cleaned_chunk, raw_chunk in zip(silent_chunks(1.5), spooky_raw_chunks):
        listener.process_chunk(cleaned_chunk, True, chunk_level(raw_chunk), raw_chunk)
    # Then the user talks over it.
    user_cleaned_chunks = voice_like_chunks(0.5)
    user_raw_chunks = voice_like_chunks(0.5, level=0.08)
    for cleaned_chunk, raw_chunk in zip(user_cleaned_chunks, user_raw_chunks):
        listener.process_chunk(cleaned_chunk, True, chunk_level(cleaned_chunk) * 1.5, raw_chunk)
    assert listener.stage == ListeningStage.CHECKING
    first_user_chunk_number = next(
        chunk_number for chunk_number, chunk in enumerate(wake_word_spotter.heard_chunks) if chunk in set(user_raw_chunks)
    )
    # Spooky's own words before the user's would run into "hey spooky" and hide it.
    assert first_user_chunk_number <= CHUNKS_BEFORE_TALK_OVER_ONSET


def test_without_spooky_talking_the_spotter_hears_the_cleaned_audio():
    wake_word_spotter = RecordingWakeWordSpotter(hears_at_chunk_number=None)
    listener, _ = make_listener(wake_word_spotter)
    cleaned_chunks = voice_like_chunks(1.0)
    for cleaned_chunk, raw_chunk in zip(cleaned_chunks, voice_like_chunks(1.0, level=0.08)):
        listener.process_chunk(cleaned_chunk, False, chunk_level(cleaned_chunk), raw_chunk)
    assert wake_word_spotter.heard_chunks and set(wake_word_spotter.heard_chunks) <= set(cleaned_chunks)


def test_nothing_ducks_when_spooky_is_quiet():
    talked_over = []
    listener = HandsFreeListener(
        wake_word_spotter=FakeWakeWordSpotter(hears_at_chunk_number=None),
        on_wake_word_heard=lambda: None,
        on_turn_ended=lambda: None,
        on_talking_over_spooky=lambda: talked_over.append(True),
    )
    feed(listener, voice_like_chunks(2.0))
    assert talked_over == []


def test_quieter_voices_do_not_keep_a_turn_going():
    detector = SpeechTurnDetector(turn_end_silence_seconds=0.7)
    detector.start_turn_at_level(0.05)
    # Someone 20 dB further away keeps talking: for this turn that's silence.
    events = [detector.process_chunk(chunk) for chunk in voice_like_chunks(2.0, level=0.005)]
    assert events.index(TurnEvent.TURN_ENDED) * 0.05 == pytest.approx(0.65, abs=0.051)


def test_the_wake_speaker_keeps_the_turn_going_but_not_forever():
    detector = SpeechTurnDetector(turn_end_silence_seconds=0.7)
    detector.start_turn_at_level(0.05)
    events = [detector.process_chunk(chunk) for chunk in voice_like_chunks(MAXIMUM_SPOKEN_TO_TURN_SECONDS + 2, level=0.04)]
    assert events.index(TurnEvent.TURN_ENDED) * 0.05 == pytest.approx(MAXIMUM_SPOKEN_TO_TURN_SECONDS - 0.05, abs=0.051)


# MARK: Triple tap, filler words


def test_three_quick_ctrl_taps_toggle():
    detector = TripleTapDetector()
    results = []
    for tap_time in (0.0, 0.3, 0.6):
        detector.handle_tap_key_pressed(tap_time)
        results.append(detector.handle_tap_key_released(tap_time + 0.08))
    assert results == [False, False, True]


def test_slow_taps_long_holds_and_shortcuts_do_not_toggle():
    slow = TripleTapDetector()
    assert not any(slow.handle_tap_key_pressed(tap_time) or slow.handle_tap_key_released(tap_time + 0.08) for tap_time in (0.0, 1.5, 3.0))

    held = TripleTapDetector()
    held.handle_tap_key_pressed(0.0)
    held.handle_tap_key_released(0.08)
    held.handle_tap_key_pressed(0.3)
    held.handle_tap_key_released(1.0)  # held too long: ctrl used for something else
    held.handle_tap_key_pressed(1.2)
    assert not held.handle_tap_key_released(1.28)

    with_shortcut = TripleTapDetector()
    with_shortcut.handle_tap_key_pressed(0.0)
    with_shortcut.handle_tap_key_released(0.08)
    with_shortcut.handle_tap_key_pressed(0.3)
    with_shortcut.handle_other_key_pressed()  # ctrl + C
    with_shortcut.handle_tap_key_released(0.38)
    with_shortcut.handle_tap_key_pressed(0.6)
    assert not with_shortcut.handle_tap_key_released(0.68)


def test_filler_only_turns_are_ignored():
    assert _is_only_filler_words("Um.") and _is_only_filler_words("uh, hmm")
    assert not _is_only_filler_words("um where is the clock")
    assert not _is_only_filler_words("")


# MARK: Remembering hands-free between launches


def make_preferences(monkeypatch, tmp_path) -> UserPreferences:
    monkeypatch.setattr(app_configuration_module, "APP_DATA_DIRECTORY", tmp_path)
    user_preferences = UserPreferences()
    user_preferences.preferences_file_path = tmp_path / "preferences.json"
    user_preferences.preference_values = {}
    return user_preferences


def make_fake_manager(user_preferences: UserPreferences, is_hands_free_enabled: bool = False) -> MagicMock:
    # Only the logic under test runs; everything it touches (microphone, pill, listener) is a mock.
    fake_manager = MagicMock()
    fake_manager.user_preferences = user_preferences
    fake_manager.is_hands_free_enabled = is_hands_free_enabled
    fake_manager.has_completed_onboarding = True
    fake_manager.needs_api_key = False
    return fake_manager


def test_hands_free_is_off_on_a_fresh_install(monkeypatch, tmp_path):
    assert make_preferences(monkeypatch, tmp_path).is_hands_free_mode_enabled is False


def test_turning_hands_free_on_and_off_is_saved_to_disk(monkeypatch, tmp_path):
    user_preferences = make_preferences(monkeypatch, tmp_path)
    fake_manager = make_fake_manager(user_preferences)
    CompanionManager.set_hands_free_enabled(fake_manager, True)
    assert '"isHandsFreeModeEnabled": true' in user_preferences.preferences_file_path.read_text("utf-8")
    CompanionManager.set_hands_free_enabled(fake_manager, False)
    assert '"isHandsFreeModeEnabled": false' in user_preferences.preferences_file_path.read_text("utf-8")


def test_a_microphone_that_fails_to_open_does_not_forget_the_choice(monkeypatch, tmp_path):
    user_preferences = make_preferences(monkeypatch, tmp_path)
    fake_manager = make_fake_manager(user_preferences)
    fake_manager._update_microphone.return_value = False
    CompanionManager.set_hands_free_enabled(fake_manager, True)
    assert user_preferences.is_hands_free_mode_enabled is True


@pytest.mark.parametrize(
    "is_remembered, has_completed_onboarding, has_permission, should_turn_on",
    [
        (True, True, True, True),
        (False, True, True, False),
        (True, False, True, False),
        (True, True, False, False),
    ],
)
def test_hands_free_comes_back_on_only_when_remembered_and_allowed(
    monkeypatch, tmp_path, is_remembered, has_completed_onboarding, has_permission, should_turn_on
):
    user_preferences = make_preferences(monkeypatch, tmp_path)
    user_preferences.is_hands_free_mode_enabled = is_remembered
    fake_manager = make_fake_manager(user_preferences)
    fake_manager.has_completed_onboarding = has_completed_onboarding
    monkeypatch.setattr(companion_manager_module, "has_microphone_permission", lambda: has_permission)
    CompanionManager._restore_hands_free_mode_if_remembered(fake_manager)
    assert fake_manager.set_hands_free_enabled.called is should_turn_on


# MARK: Echo cancelling


def test_echo_canceller_removes_spookys_voice_once_it_has_learned_the_room():
    pytest.importorskip("livekit")
    from spooky.voice.echo_canceller import EchoCanceller

    random_generator = numpy.random.default_rng(1)
    seconds = 16  # the made-up voice is silent about 40% of the time; 8 s of it must be heard
    sample_count = seconds * REFERENCE_SAMPLE_RATE
    spooky_voice = random_generator.normal(0, 3000, sample_count) * (numpy.sin(numpy.arange(sample_count) / 1600) > -0.3)
    playback_reference = PlaybackReference()
    playback_reference.add_played_clip(100.0, spooky_voice.astype(numpy.int16), REFERENCE_SAMPLE_RATE)
    echo = numpy.zeros(sample_count)
    echo_delay_samples = int(0.12 * REFERENCE_SAMPLE_RATE)
    echo[echo_delay_samples:] = 0.4 * spooky_voice[:-echo_delay_samples]
    microphone = echo + random_generator.normal(0, 30, sample_count)

    echo_canceller = EchoCanceller(playback_reference)
    assert not echo_canceller.can_hear_the_user_over_spooky
    cleaned = numpy.zeros(sample_count)
    for start in range(0, sample_count, CHUNK_SAMPLES):
        chunk = numpy.clip(microphone[start : start + CHUNK_SAMPLES], -32768, 32767).astype(numpy.int16).tobytes()
        cleaned[start : start + CHUNK_SAMPLES] = numpy.frombuffer(
            echo_canceller.clean_chunk(chunk, 100.0 + start / REFERENCE_SAMPLE_RATE), dtype=numpy.int16
        )
    assert echo_canceller.can_hear_the_user_over_spooky
    last_seconds = slice(13 * REFERENCE_SAMPLE_RATE, sample_count)
    removed_decibels = 10 * numpy.log10(numpy.mean(microphone[last_seconds] ** 2) / numpy.mean(cleaned[last_seconds] ** 2))
    assert removed_decibels > 20


def test_quieter_speech_after_calibration_is_detected():
    detector = SpeechTurnDetector()
    quiet = [bytes(CHUNK_SAMPLES * 2)] * 30
    events = [detector.process_chunk(chunk) for chunk in quiet + voice_like_chunks(1.0, level=0.00048)]
    assert TurnEvent.SPEECH_STARTED in events


def test_unmatched_turn_can_be_rechecked_locally_without_triggering_a_normal_turn():
    listener, events = make_listener(FakeWakeWordSpotter(hears_at_chunk_number=None))
    unmatched = []
    listener.on_unmatched_turn = unmatched.append
    feed(listener, silent_chunks(1.0) + voice_like_chunks(1.5) + silent_chunks(1))
    assert len(unmatched) == 1 and unmatched[0]
    assert events == {"wake_word_heard": 0, "turn_ended": 0}
    # Force a single long turn. The adaptive noise detector normally splits steady synthetic tones.
    listener.turn_detector.process_chunk = MagicMock(
        side_effect=[TurnEvent.SPEECH_STARTED] + [None] * 138 + [TurnEvent.TURN_ENDED]
    )
    feed(listener, voice_like_chunks(7.0))
    assert len(unmatched) == 1
