import numpy
import pytest

from spooky.core.companion_manager import _is_only_filler_words
from spooky.voice.hands_free_listener import PRE_ROLL_CHUNK_COUNT, HandsFreeListener
from spooky.voice.playback_reference import REFERENCE_SAMPLE_RATE, PlaybackReference, resample_to_reference_rate
from spooky.voice.push_to_talk_shortcut_monitor import TripleTapDetector
from spooky.voice.speech_turn_detector import SpeechTurnDetector, TurnEvent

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


# MARK: Hands-free listener


def test_listener_hands_over_the_pre_roll_and_the_turn_in_order():
    started, ended, received = [], [], []
    listener = HandsFreeListener(on_speech_started=lambda: started.append(True), on_turn_ended=lambda: ended.append(True), turn_end_silence_seconds=0.5)
    quiet_chunks = silent_chunks(2.0)
    spoken_chunks = voice_like_chunks(1.0)
    for chunk in quiet_chunks:
        listener.process_chunk(chunk, False, chunk_level(chunk))
    for chunk_index, chunk in enumerate(spoken_chunks):
        listener.process_chunk(chunk, False, chunk_level(chunk))
        if started and not received:
            listener.attach_turn_audio_sink(received.append)
            chunks_at_attach = chunk_index + 1
    assert started
    # The last 1.5 s before speech was detected, then everything since, in order.
    expected = (quiet_chunks + spoken_chunks)[len(quiet_chunks) + chunks_at_attach - PRE_ROLL_CHUNK_COUNT :]
    assert received == expected
    for chunk in silent_chunks(1.0):
        listener.process_chunk(chunk, False, chunk_level(chunk))
    assert ended


def test_ending_the_turn_stops_sending_audio():
    received = []
    listener = HandsFreeListener(on_speech_started=lambda: None, on_turn_ended=lambda: None)
    for chunk in voice_like_chunks(0.5):
        listener.process_chunk(chunk, False, chunk_level(chunk))
    listener.attach_turn_audio_sink(received.append)
    count_before = len(received)
    listener.end_turn()
    for chunk in voice_like_chunks(0.2):
        listener.process_chunk(chunk, False, chunk_level(chunk))
    assert len(received) == count_before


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
