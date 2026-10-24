"""
Microphone capture. Replaces the AVAudioEngine part of
BuddyDictationManager.swift and the PCM16 conversion in
BuddyAudioConversionSupport.swift: sounddevice hands us 16 kHz mono PCM16
directly, which is exactly what AssemblyAI expects.

Each chunk goes through the echo canceller first, so Spooky's own voice
coming out of the speakers is removed before anything listens to it.
"""

import logging
import time
from typing import Callable

import numpy
import sounddevice

from spooky.voice.echo_canceller import EchoCanceller

logger = logging.getLogger(__name__)

MICROPHONE_SAMPLE_RATE = 16_000
# 50 ms chunks. AssemblyAI accepts 50-1000 ms per message.
MICROPHONE_CHUNK_FRAME_COUNT = 800


class MicrophoneUnavailableError(Exception):
    pass


class MicrophoneCapture:
    def __init__(
        self,
        on_audio_chunk: Callable[[bytes, float, float, bytes], None],
        on_audio_power_level: Callable[[float], None],
        echo_canceller: EchoCanceller | None = None,
    ) -> None:
        # on_audio_chunk(echo-cancelled pcm16 bytes, time.monotonic() of the chunk's first
        # sample, RMS level before echo cancelling on a -1..1 scale, the raw pcm16 bytes).
        self.on_audio_chunk = on_audio_chunk
        self.on_audio_power_level = on_audio_power_level
        self.echo_canceller = echo_canceller
        self.input_stream: sounddevice.RawInputStream | None = None

    @property
    def is_running(self) -> bool:
        return self.input_stream is not None

    def start(self) -> None:
        if self.input_stream is not None:
            return
        try:
            self.input_stream = sounddevice.RawInputStream(
                samplerate=MICROPHONE_SAMPLE_RATE,
                channels=1,
                dtype="int16",
                blocksize=MICROPHONE_CHUNK_FRAME_COUNT,
                callback=self._handle_audio_block,
            )
            self.input_stream.start()
        except sounddevice.PortAudioError as error:
            self.input_stream = None
            raise MicrophoneUnavailableError(
                "Could not open the microphone. Check Windows Settings > Privacy & security > "
                f"Microphone > 'Let desktop apps access your microphone'. ({error})"
            ) from error

    def stop(self) -> None:
        if self.input_stream is None:
            return
        try:
            self.input_stream.stop()
            self.input_stream.close()
        finally:
            self.input_stream = None
            self.on_audio_power_level(0.0)

    def _handle_audio_block(self, input_data, frame_count, time_info, status_flags) -> None:
        # Runs on PortAudio's audio thread: keep it short, no UI work here.
        # The callback runs just after the block was recorded; labelling the block
        # by this moment (slightly late) keeps the echo canceller's reference ahead of its echo.
        capture_start_time = time.monotonic() - frame_count / MICROPHONE_SAMPLE_RATE
        raw_audio_chunk_bytes = bytes(input_data)
        level_before_echo_cancelling = _root_mean_square_level(raw_audio_chunk_bytes)
        audio_chunk_bytes = raw_audio_chunk_bytes
        if self.echo_canceller is not None:
            audio_chunk_bytes = self.echo_canceller.clean_chunk(raw_audio_chunk_bytes, capture_start_time)
        self.on_audio_chunk(audio_chunk_bytes, capture_start_time, level_before_echo_cancelling, raw_audio_chunk_bytes)
        # The waveform follows the user's voice, not Spooky's echo.
        self.on_audio_power_level(_root_mean_square_level(audio_chunk_bytes))


def _root_mean_square_level(pcm16_audio_bytes: bytes) -> float:
    samples_as_float = numpy.frombuffer(pcm16_audio_bytes, dtype=numpy.int16).astype(numpy.float32) / 32768.0
    return float(numpy.sqrt(numpy.mean(samples_as_float * samples_as_float))) if len(samples_as_float) else 0.0
