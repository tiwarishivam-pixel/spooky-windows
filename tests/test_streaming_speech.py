import threading
import time

import numpy
import pytest

import spooky.voice.elevenlabs_tts_client as tts_module
from spooky.voice.elevenlabs_tts_client import PCM_SAMPLE_RATE, StreamingSpeech, SynthesizedSpeech
from spooky.voice.playback_reference import PlaybackReference


class FakeTTSClient:
    """Returns silence lasting 0.1 s per 10 characters; "fail" raises like a rejected request."""

    def __init__(self) -> None:
        self.playback_expected_end_time = 0.0
        self.playback_reference = PlaybackReference()

    def synthesize(self, text: str) -> SynthesizedSpeech:
        if text == "fail":
            raise RuntimeError("TTS API error (402)")
        sample_count = int(PCM_SAMPLE_RATE * len(text) / 100)
        return SynthesizedSpeech(pcm_samples=numpy.zeros(sample_count, dtype=numpy.int16), text_length=len(text), character_start_seconds=())


@pytest.fixture(autouse=True)
def silent_sound_device(monkeypatch):
    monkeypatch.setattr(tts_module.sounddevice, "play", lambda samples, samplerate: None)
    monkeypatch.setattr(tts_module.sounddevice, "stop", lambda: None)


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
