import numpy
import pytest

from spooky.voice.raw_microphone_conditioner import (
    OUTPUT_CHUNK_FRAME_COUNT,
    OUTPUT_SAMPLE_RATE,
    RawMicrophoneConditioner,
)


def run_through_conditioner(frames_by_channel: numpy.ndarray, input_sample_rate: int) -> numpy.ndarray:
    conditioner = RawMicrophoneConditioner(input_sample_rate)
    block_frame_count = input_sample_rate // 20
    chunks = []
    for start in range(0, len(frames_by_channel), block_frame_count):
        chunks.extend(conditioner.process(frames_by_channel[start : start + block_frame_count]))
    assert all(len(chunk) == OUTPUT_CHUNK_FRAME_COUNT * 2 for chunk in chunks)
    return numpy.frombuffer(b"".join(chunks), dtype=numpy.int16).astype(numpy.float64) / 32768


def tone(frequency_hz: float, amplitude: float, seconds: float, sample_rate: int) -> numpy.ndarray:
    return amplitude * numpy.sin(2 * numpy.pi * frequency_hz * numpy.arange(int(seconds * sample_rate)) / sample_rate)


def level_at(signal: numpy.ndarray, frequency_hz: float) -> float:
    """Amplitude of one frequency, ignoring the start while the filter settles."""
    settled = signal[OUTPUT_SAMPLE_RATE // 2 :]
    times = numpy.arange(len(settled)) / OUTPUT_SAMPLE_RATE
    return 2 * abs(numpy.mean(settled * numpy.exp(-2j * numpy.pi * frequency_hz * times)))


@pytest.mark.parametrize("input_sample_rate", [48_000, 44_100, 16_000])
def test_keeps_speech_and_removes_rumble_at_any_device_rate(input_sample_rate):
    # What the Intel array delivers: strong rumble at 9 Hz and 60 Hz, a voice-band tone far quieter.
    mono = (
        tone(9, 0.5, 3, input_sample_rate) + tone(60, 0.1, 3, input_sample_rate) + tone(1000, 0.05, 3, input_sample_rate)
    )
    output = run_through_conditioner(numpy.column_stack((mono, mono)), input_sample_rate)
    assert level_at(output, 1000) == pytest.approx(0.05, rel=0.1)
    assert level_at(output, 9) < 0.0005
    assert level_at(output, 60) < 0.01


def test_a_dead_channel_only_costs_half_the_level():
    voice_channel = tone(1000, 0.2, 2, 48_000)
    noise_channel = numpy.random.default_rng(1).normal(0, 0.009, len(voice_channel))
    for channels in [(noise_channel, voice_channel), (voice_channel, noise_channel)]:
        output = run_through_conditioner(numpy.column_stack(channels), 48_000)
        assert level_at(output, 1000) == pytest.approx(0.1, rel=0.1)


def test_samples_past_full_scale_are_turned_down_not_clipped():
    # A raw float stream really does go past 1.0.
    loud = tone(1000, 4.0, 2, 48_000)
    output = run_through_conditioner(numpy.column_stack((loud, loud)), 48_000)
    settled = output[OUTPUT_SAMPLE_RATE // 2 :]
    assert numpy.abs(settled).max() == pytest.approx(0.8, abs=0.05)
    # Still a clean tone: nearly all the signal's energy is at its own frequency.
    assert level_at(output, 1000) ** 2 / 2 > 0.95 * numpy.mean(settled**2)


def test_quiet_sound_is_never_turned_up():
    output = run_through_conditioner(numpy.column_stack((tone(1000, 0.01, 2, 48_000),)), 48_000)
    assert level_at(output, 1000) == pytest.approx(0.01, rel=0.1)


def test_no_clicks_where_blocks_and_chunks_join():
    # Uneven block sizes: a smooth tone in must be a smooth tone out, with no jumps at the joins.
    conditioner = RawMicrophoneConditioner(44_100)
    signal = tone(440, 0.3, 3, 44_100)
    chunks = []
    start = 0
    for block_frame_count in [441, 2205, 1000, 3000, 1] * 200:
        block = signal[start : start + block_frame_count]
        start += block_frame_count
        if len(block):
            chunks.extend(conditioner.process(block.reshape(-1, 1)))
    output = numpy.frombuffer(b"".join(chunks), dtype=numpy.int16).astype(numpy.float64) / 32768
    settled = output[OUTPUT_SAMPLE_RATE // 2 :]
    largest_natural_step = 2 * numpy.pi * 440 / OUTPUT_SAMPLE_RATE * 0.3
    assert numpy.abs(numpy.diff(settled)).max() < largest_natural_step * 1.2
    assert len(output) / OUTPUT_SAMPLE_RATE == pytest.approx(3, abs=0.1)
