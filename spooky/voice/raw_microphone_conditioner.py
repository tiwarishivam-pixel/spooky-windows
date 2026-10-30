"""
Turns a microphone's raw stream into the 16 kHz mono chunks the rest of Spooky uses.

Raw mode skips Windows' audio processing, which on some laptops is what makes the
microphone silent (see microphone_capture.py). That processing also did useful work,
which has to happen here instead. Measured on an Intel Smart Sound microphone array:

  - Only one of its two channels carries the microphone; the other is faint noise.
    Mixing them costs 6 dB and works whichever channel it is.
  - 95% of the energy is rumble under 150 Hz (the desk, the laptop's own vibration),
    enough to hide a voice from the recognizer, so it is filtered out.
  - Samples go far past full scale (4.9 was seen), so loud stretches are turned down
    rather than left to clip. Nothing is ever turned up: how loud speech is compared
    with the room is what the turn detector goes by.

Pure numpy and no audio devices, so it can be tested. Call process from one thread only.
"""

import numpy

OUTPUT_SAMPLE_RATE = 16_000
OUTPUT_CHUNK_FRAME_COUNT = 800
RUMBLE_CUTOFF_HZ = 130.0
RUMBLE_FILTER_TAP_COUNT = 255
# The loudest recent sample is brought down to this, leaving room below full scale.
LIMITER_TARGET_PEAK = 0.8
# Per chunk (50 ms): the limiter lets go by half in about 3 s, so it doesn't pump between words.
LIMITER_RELEASE_PER_CHUNK = 0.99


def make_rumble_filter_taps() -> numpy.ndarray:
    """A windowed-sinc high-pass filter. Linear phase, and only 8 ms of delay at 16 kHz."""
    center = (RUMBLE_FILTER_TAP_COUNT - 1) / 2
    positions = numpy.arange(RUMBLE_FILTER_TAP_COUNT) - center
    cutoff_fraction = 2 * RUMBLE_CUTOFF_HZ / OUTPUT_SAMPLE_RATE
    low_pass_taps = cutoff_fraction * numpy.sinc(cutoff_fraction * positions) * numpy.hamming(RUMBLE_FILTER_TAP_COUNT)
    low_pass_taps /= low_pass_taps.sum()
    high_pass_taps = -low_pass_taps
    high_pass_taps[int(center)] += 1.0
    return high_pass_taps


class RawMicrophoneConditioner:
    def __init__(self, input_sample_rate: int) -> None:
        self.input_samples_per_output_sample = input_sample_rate / OUTPUT_SAMPLE_RATE
        # Averaging before picking samples keeps speech-band sound and most of what would alias.
        self.smoothing_length = max(1, round(self.input_samples_per_output_sample))
        self.unread_input_samples = numpy.zeros(0, dtype=numpy.float64)
        self.next_read_position = 0.0
        self.resampled_samples = numpy.zeros(0, dtype=numpy.float64)
        self.rumble_filter_taps = make_rumble_filter_taps()
        self.rumble_filter_history = numpy.zeros(RUMBLE_FILTER_TAP_COUNT - 1, dtype=numpy.float64)
        self.limiter_peak = 0.0

    def process(self, frames_by_channel: numpy.ndarray) -> list[bytes]:
        """frames_by_channel is float samples shaped (frames, channels). Returns finished PCM16 chunks, often none."""
        self._resample(numpy.asarray(frames_by_channel, dtype=numpy.float64).mean(axis=1))
        finished_chunks = []
        while len(self.resampled_samples) >= OUTPUT_CHUNK_FRAME_COUNT:
            chunk_samples = self.resampled_samples[:OUTPUT_CHUNK_FRAME_COUNT]
            self.resampled_samples = self.resampled_samples[OUTPUT_CHUNK_FRAME_COUNT:]
            finished_chunks.append(self._limit_to_pcm16(self._remove_rumble(chunk_samples)))
        return finished_chunks

    def _resample(self, mono_samples: numpy.ndarray) -> None:
        samples = numpy.concatenate((self.unread_input_samples, mono_samples))
        if len(samples) < self.smoothing_length + 1:
            self.unread_input_samples = samples
            return
        smoothing_window = numpy.ones(self.smoothing_length) / self.smoothing_length
        smoothed_samples = numpy.convolve(samples, smoothing_window, mode="valid")
        read_positions = numpy.arange(self.next_read_position, len(smoothed_samples) - 1, self.input_samples_per_output_sample)
        if len(read_positions):
            self.resampled_samples = numpy.concatenate(
                (self.resampled_samples, numpy.interp(read_positions, numpy.arange(len(smoothed_samples)), smoothed_samples))
            )
            self.next_read_position = read_positions[-1] + self.input_samples_per_output_sample
        # Keep what the next block's positions still need, and renumber from there.
        whole_samples_used = int(self.next_read_position)
        self.unread_input_samples = samples[whole_samples_used:]
        self.next_read_position -= whole_samples_used

    def _remove_rumble(self, chunk_samples: numpy.ndarray) -> numpy.ndarray:
        with_history = numpy.concatenate((self.rumble_filter_history, chunk_samples))
        self.rumble_filter_history = with_history[-(RUMBLE_FILTER_TAP_COUNT - 1) :]
        return numpy.convolve(with_history, self.rumble_filter_taps, mode="valid")

    def _limit_to_pcm16(self, chunk_samples: numpy.ndarray) -> bytes:
        self.limiter_peak = max(float(numpy.abs(chunk_samples).max()), self.limiter_peak * LIMITER_RELEASE_PER_CHUNK)
        gain = min(1.0, LIMITER_TARGET_PEAK / self.limiter_peak) if self.limiter_peak > 0 else 1.0
        return numpy.clip(chunk_samples * gain * 32768, -32768, 32767).astype(numpy.int16).tobytes()
