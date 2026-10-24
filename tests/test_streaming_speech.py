import threading
import time

import numpy
import pytest

import spooky.voice.speaker_output as speaker_output_module
from spooky.voice.elevenlabs_tts_client import PCM_SAMPLE_RATE, StreamingSpeech, SynthesizedSpeech
from spooky.voice.playback_reference import REFERENCE_SAMPLE_RATE, PlaybackReference
from spooky.voice.speaker_output import DUCK_HANGOVER_SECONDS, DUCKED_VOLUME, LONGEST_DUCK_SECONDS, SpeakerOutput


class FakeOutputStream:
    """Stands in for a sound card: nothing plays, and tests pull blocks through the callback themselves."""

    def __init__(self, samplerate, channels, dtype, callback) -> None:
        self.callback = callback
        self.is_closed = False

    def start(self) -> None:
        pass

    def abort(self, ignore_errors=True) -> None:
        pass

    def close(self, ignore_errors=True) -> None:
        self.is_closed = True

    def pull_block(self, frame_count: int) -> numpy.ndarray:
        output_block = numpy.full((frame_count, 1), numpy.nan, dtype=numpy.float32)
        try:
            self.callback(output_block, frame_count, None, None)
        except speaker_output_module.sounddevice.CallbackStop:
            pass
        return output_block[:, 0]


class FakeTTSClient:
    """Returns silence lasting 0.1 s per 10 characters; "fail" raises like a rejected request."""

    def __init__(self) -> None:
        self.playback_expected_end_time = 0.0
        self.playback_reference = PlaybackReference()
        self.speaker_output = SpeakerOutput(self.playback_reference)

    def synthesize(self, text: str) -> SynthesizedSpeech:
        if text == "fail":
            raise RuntimeError("TTS API error (402)")
        sample_count = int(PCM_SAMPLE_RATE * len(text) / 100)
        return SynthesizedSpeech(pcm_samples=numpy.zeros(sample_count, dtype=numpy.int16), text_length=len(text), character_start_seconds=())


@pytest.fixture(autouse=True)
def silent_sound_device(monkeypatch):
    monkeypatch.setattr(speaker_output_module.sounddevice, "OutputStream", FakeOutputStream)


def run_pieces(piece_texts: list[str]):
    started_pieces = []
    errors = []
    all_done = threading.Event()
    streaming_speech = StreamingSpeech(FakeTTSClient(), on_speech_error=errors.append)
    for piece_text in piece_texts:
        streaming_speech.add_piece(piece_text, lambda timing, piece_text=piece_text: started_pieces.append((piece_text, timing)))
    streaming_speech.finish()
    deadline = time.monotonic() + 5
    while streaming_speech.is_active and time.monotonic() < deadline:
        time.sleep(0.01)
    all_done.set()
    return started_pieces, errors, streaming_speech


def test_pieces_play_in_order_back_to_back():
    started_pieces, errors, streaming_speech = run_pieces(["a" * 20, "b" * 10, "c" * 15])
    assert [text[0] for text, _ in started_pieces] == ["a", "b", "c"]
    for (_, earlier), (_, later) in zip(started_pieces, started_pieces[1:]):
        assert later.playback_start_time >= earlier.playback_end_time - 0.005
    assert not errors and not streaming_speech.is_active


def test_silent_piece_waits_for_the_words_before_it():
    started_pieces, _, _ = run_pieces(["a" * 30, ""])
    spoken_piece, silent_piece = started_pieces[0][1], started_pieces[1][1]
    assert silent_piece.duration_seconds == 0
    assert silent_piece.playback_start_time >= spoken_piece.playback_end_time - 0.005


def test_a_failed_piece_is_reported_once_and_the_rest_still_play():
    started_pieces, errors, _ = run_pieces(["fail", "b" * 10, "fail"])
    assert [text for text, _ in started_pieces] == ["b" * 10]
    assert len(errors) == 1


def test_stop_ends_playback_early():
    streaming_speech = StreamingSpeech(FakeTTSClient(), on_speech_error=lambda error: None)
    streaming_speech.add_piece("a" * 300, lambda timing: None)  # three seconds
    time.sleep(0.2)
    stop_time = time.monotonic()
    streaming_speech.stop()
    while streaming_speech.is_active and time.monotonic() < stop_time + 1:
        time.sleep(0.01)
    assert not streaming_speech.is_active
    assert time.monotonic() - stop_time < 0.5


def test_acknowledgement_plays_first_when_the_answer_has_not_started():
    started_pieces = []
    streaming_speech = StreamingSpeech(FakeTTSClient(), on_speech_error=lambda error: None)
    acknowledgement = SynthesizedSpeech(pcm_samples=numpy.zeros(int(PCM_SAMPLE_RATE * 0.2), dtype=numpy.int16), text_length=10, character_start_seconds=())
    acknowledgement_queued_time = time.monotonic()
    assert streaming_speech.play_acknowledgement_if_nothing_queued(acknowledgement)
    streaming_speech.add_piece("a" * 10, lambda timing: started_pieces.append(timing))
    streaming_speech.finish()
    deadline = time.monotonic() + 5
    while streaming_speech.is_active and time.monotonic() < deadline:
        time.sleep(0.01)
    (first_piece,) = started_pieces
    assert first_piece.playback_start_time >= acknowledgement_queued_time + 0.2 - 0.01


def test_no_acknowledgement_once_the_answer_is_queued():
    streaming_speech = StreamingSpeech(FakeTTSClient(), on_speech_error=lambda error: None)
    streaming_speech.add_piece("a" * 10, lambda timing: None)
    deadline = time.monotonic() + 5
    while not streaming_speech.has_queued_any_piece and time.monotonic() < deadline:
        time.sleep(0.01)
    acknowledgement = SynthesizedSpeech(pcm_samples=numpy.zeros(100, dtype=numpy.int16), text_length=1, character_start_seconds=())
    assert not streaming_speech.play_acknowledgement_if_nothing_queued(acknowledgement)
    streaming_speech.stop()


# MARK: Ducking


def test_ducking_glides_down_and_comes_back_up():
    playback_reference = PlaybackReference()
    now = time.monotonic()
    playback_reference.change_volume_at(now, 0.2)
    playback_reference.change_volume_at(now + 2.5, 1.0)
    volumes = playback_reference.volumes_at(now + numpy.array([-0.01, 0.01, 0.05, 2.0, 2.6]))
    assert volumes == pytest.approx([1.0, 0.6, 0.2, 0.2, 1.0], abs=0.01)


def test_a_new_duck_replaces_the_pending_return_to_full_volume():
    playback_reference = PlaybackReference()
    now = time.monotonic()
    playback_reference.change_volume_at(now, 0.2)
    playback_reference.change_volume_at(now + 2.5, 1.0)
    playback_reference.change_volume_at(now + 2.0, 0.2)  # someone talked over Spooky again
    playback_reference.change_volume_at(now + 4.5, 1.0)
    assert playback_reference.volumes_at(now + numpy.array([2.7, 4.6])) == pytest.approx([0.2, 1.0])


def test_the_echo_reference_is_turned_down_with_the_speakers():
    playback_reference = PlaybackReference()
    playback_reference.add_played_clip(10.0, numpy.full(REFERENCE_SAMPLE_RATE, 1000, dtype=numpy.int16), REFERENCE_SAMPLE_RATE)
    playback_reference.change_volume_at(10.5, 0.2)
    assert playback_reference.samples_for(10.2, 160) == pytest.approx(numpy.full(160, 1000), abs=1)
    assert playback_reference.samples_for(10.7, 160) == pytest.approx(numpy.full(160, 200), abs=1)


def test_speaker_output_plays_at_the_volume_the_reference_holds():
    speaker_output = SpeakerOutput(PlaybackReference())
    clip = numpy.full(PCM_SAMPLE_RATE, 16384, dtype=numpy.int16)  # one second at half scale
    start_time = speaker_output.play(clip, PCM_SAMPLE_RATE)
    speaker_output.playback_reference.change_volume_at(start_time + 0.5, DUCKED_VOLUME)
    first_half = speaker_output.output_stream.pull_block(PCM_SAMPLE_RATE // 2 - 10)
    second_half = speaker_output.output_stream.pull_block(PCM_SAMPLE_RATE // 2 + 100)
    assert first_half == pytest.approx(0.5)
    assert second_half[1000:PCM_SAMPLE_RATE // 2] == pytest.approx(0.5 * DUCKED_VOLUME)
    assert not second_half[PCM_SAMPLE_RATE // 2 + 10 :].any()  # the clip is over: silence
    # What the echo canceller is shown matches what was played.
    reference_slice = speaker_output.playback_reference.samples_for(start_time + 0.8, 160)
    assert reference_slice == pytest.approx(numpy.full(160, 16384 * DUCKED_VOLUME), abs=2)


def test_a_duck_never_changes_audio_already_sent_to_the_sound_card():
    speaker_output = SpeakerOutput(PlaybackReference())
    start_time = speaker_output.play(numpy.full(PCM_SAMPLE_RATE * 5, 16384, dtype=numpy.int16), PCM_SAMPLE_RATE)
    speaker_output.output_stream.pull_block(PCM_SAMPLE_RATE)  # the sound card took the first second already
    speaker_output.duck()
    volumes = speaker_output.playback_reference.volumes_at(
        numpy.array([start_time + 0.99, start_time + 1.1, start_time + 1.1 + DUCK_HANGOVER_SECONDS])
    )
    assert volumes == pytest.approx([1.0, DUCKED_VOLUME, 1.0])


@pytest.fixture
def simulated_clock(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(speaker_output_module.time, "monotonic", lambda: clock[0])
    return clock


def test_spooky_stays_down_while_someone_keeps_talking_over_it(simulated_clock):
    speaker_output = SpeakerOutput(PlaybackReference())
    for _ in range(20):  # one second of chunks that sound like the user
        speaker_output.duck()
        simulated_clock[0] += 0.05
    volumes = speaker_output.playback_reference.volumes_at(
        numpy.array([1000.5, 1000.9 + DUCK_HANGOVER_SECONDS - 0.05, 1000.95 + DUCK_HANGOVER_SECONDS + 0.05])
    )
    assert volumes == pytest.approx([DUCKED_VOLUME, DUCKED_VOLUME, 1.0])
    # Stretching the duck doesn't pile up volume changes.
    assert len(speaker_output.playback_reference.volume_changes) == 2


def test_talking_that_never_stops_ducks_spooky_only_for_a_while(simulated_clock):
    speaker_output = SpeakerOutput(PlaybackReference())

    def keep_talking(seconds: float) -> None:  # a TV, say
        for _ in range(round(seconds / 0.05)):
            speaker_output.duck()
            simulated_clock[0] += 0.05

    keep_talking(3.0)
    volumes = speaker_output.playback_reference.volumes_at(1000 + numpy.array([1.0, LONGEST_DUCK_SECONDS + 0.1]))
    assert volumes == pytest.approx([DUCKED_VOLUME, 1.0])
    keep_talking(3.0)
    volumes = speaker_output.playback_reference.volumes_at(
        1000 + numpy.array([2 * LONGEST_DUCK_SECONDS - 0.1, 2 * LONGEST_DUCK_SECONDS + 0.5])
    )
    assert volumes == pytest.approx([1.0, DUCKED_VOLUME])


def test_stopping_brings_the_volume_back_for_what_plays_next():
    speaker_output = SpeakerOutput(PlaybackReference())
    speaker_output.play(numpy.full(PCM_SAMPLE_RATE * 5, 1000, dtype=numpy.int16), PCM_SAMPLE_RATE)
    speaker_output.duck()
    speaker_output.stop()
    assert speaker_output.output_stream is None
    assert speaker_output.playback_reference.volumes_at(numpy.array([time.monotonic() + 0.05])) == pytest.approx([1.0])
