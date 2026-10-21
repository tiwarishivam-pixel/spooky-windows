"""
Push-to-talk microphone capture. Replaces the AVAudioEngine part of
BuddyDictationManager.swift and the PCM16 conversion in
BuddyAudioConversionSupport.swift: sounddevice hands us 16 kHz mono PCM16
directly, which is exactly what AssemblyAI expects.
"""

import logging
from typing import Callable

import numpy
import sounddevice

logger = logging.getLogger(__name__)

MICROPHONE_SAMPLE_RATE = 16_000
# 50 ms chunks. AssemblyAI accepts 50-1000 ms per message.
MICROPHONE_CHUNK_FRAME_COUNT = 800


class MicrophoneUnavailableError(Exception):
    pass


class MicrophoneCapture:
    def __init__(
        self,
        on_audio_chunk: Callable[[bytes], None],
        on_audio_power_level: Callable[[float], None],
    ) -> None:
        self.on_audio_chunk = on_audio_chunk
        self.on_audio_power_level = on_audio_power_level
        self.input_stream: sounddevice.RawInputStream | None = None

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
        audio_chunk_bytes = bytes(input_data)
        self.on_audio_chunk(audio_chunk_bytes)

        samples_as_float = numpy.frombuffer(audio_chunk_bytes, dtype=numpy.int16).astype(numpy.float32) / 32768.0
        root_mean_square_level = float(numpy.sqrt(numpy.mean(samples_as_float * samples_as_float)))
        self.on_audio_power_level(root_mean_square_level)
