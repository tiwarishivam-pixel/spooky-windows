"""
Microphone capture. Replaces the AVAudioEngine part of
BuddyDictationManager.swift and the PCM16 conversion in
BuddyAudioConversionSupport.swift: sounddevice hands us 16 kHz mono PCM16
directly, which is exactly what AssemblyAI expects.

Each chunk goes through the echo canceller first, so Spooky's own voice
coming out of the speakers is removed before anything listens to it.

A recording that stays open a long time can stop hearing anything without
failing: on a laptop's Intel Smart Sound microphone it kept delivering chunks
after the laptop slept, but silent ones, so neither hands-free nor
push-to-talk heard the user, while a freshly opened recording heard normal
levels. So the stream reports a pause in its audio (on_audio_paused, which
is what sleep looks like from here), and the manager reopens it then, for
every push-to-talk press, and now and then while hands-free waits.

On that same microphone, Windows' audio processing can also remove everything
before an app sees it. Windows' own level meter moves, but every normal route
(MME, DirectSound, WASAPI) delivers silence or near-silence, which comes and goes
for hours at a time. Raw mode skips that processing and always carried the sound,
so it is tried first when no particular microphone was chosen. Raw audio needs the
cleanup in raw_microphone_conditioner.py. If raw mode won't open, the normal route
is used. SPOOKY_RAW_MICROPHONE=off turns raw mode off.
"""

import logging
import time
from typing import Callable

import numpy
import sounddevice

from spooky.voice.echo_canceller import EchoCanceller
from spooky.voice.raw_microphone_conditioner import RawMicrophoneConditioner

logger = logging.getLogger(__name__)

MICROPHONE_SAMPLE_RATE = 16_000
# 50 ms chunks. AssemblyAI accepts 50-1000 ms per message.
MICROPHONE_CHUNK_FRAME_COUNT = 800
# Chunks arrive every 50 ms; a gap this long means the audio stopped (the laptop slept).
AUDIO_PAUSE_SECONDS = 2.0
# PortAudio's eStreamOptionRaw. sounddevice's WasapiSettings has no argument for it.
WASAPI_STREAM_OPTION_RAW = 1


class MicrophoneUnavailableError(Exception):
    pass


def list_microphone_names() -> list[str]:
    """
    Microphones to offer. Only the MME list: it holds what is actually present and
    converts to 16 kHz by itself, where the other audio systems list dozens of
    disconnected Bluetooth headsets and internal pins.
    """
    try:
        mme_host_api_index = next(
            index for index, host_api in enumerate(sounddevice.query_hostapis()) if host_api["name"] == "MME"
        )
        return [
            device["name"]
            for device in sounddevice.query_devices()
            if device["hostapi"] == mme_host_api_index
            and device["max_input_channels"] > 0
            and "sound mapper" not in device["name"].lower()
        ]
    except (StopIteration, sounddevice.PortAudioError) as error:
        logger.warning("Could not list microphones (%s)", type(error).__name__)
        return []


def find_input_device_index(microphone_name: str) -> int | None:
    """The device's current number, or None (the Windows default) if it isn't there right now."""
    if not microphone_name:
        return None
    try:
        for device_index, device in enumerate(sounddevice.query_devices()):
            if device["name"] == microphone_name and device["max_input_channels"] > 0:
                return device_index
    except sounddevice.PortAudioError as error:
        logger.warning("Could not look up the microphone (%s)", type(error).__name__)
    logger.info("Selected microphone isn't connected; using the Windows default")
    return None


class MicrophoneCapture:
    def __init__(
        self,
        on_audio_chunk: Callable[[bytes, float, float, bytes], None],
        on_audio_power_level: Callable[[float], None],
        echo_canceller: EchoCanceller | None = None,
        on_audio_paused: Callable[[float], None] | None = None,
        use_raw_microphone: bool = False,
    ) -> None:
        # on_audio_chunk(echo-cancelled pcm16 bytes, time.monotonic() of the chunk's first
        # sample, RMS level before echo cancelling on a -1..1 scale, the raw pcm16 bytes).
        self.on_audio_chunk = on_audio_chunk
        self.on_audio_power_level = on_audio_power_level
        self.echo_canceller = echo_canceller
        # on_audio_paused(seconds without audio), on the audio thread, when chunks resume after a gap.
        self.on_audio_paused = on_audio_paused
        self.input_stream: sounddevice.RawInputStream | sounddevice.InputStream | None = None
        self.use_raw_microphone = use_raw_microphone
        self.raw_microphone_conditioner: RawMicrophoneConditioner | None = None
        # Chosen in the panel; empty means the Windows default.
        self.selected_microphone_name = ""
        self.opened_at: float | None = None
        self.last_chunk_time: float | None = None

    @property
    def is_running(self) -> bool:
        return self.input_stream is not None

    @property
    def seconds_open(self) -> float:
        return 0.0 if self.opened_at is None else time.monotonic() - self.opened_at

    def start(self) -> None:
        if self.input_stream is not None:
            return
        # A new recording: the time since the last chunk of an old one is not a pause.
        self.last_chunk_time = None
        device_index = find_input_device_index(self.selected_microphone_name)
        if device_index is None and self.use_raw_microphone and self._open_raw_stream():
            self.opened_at = time.monotonic()
            return
        try:
            try:
                self._open_stream(device_index)
            except sounddevice.PortAudioError as error:
                if device_index is None:
                    raise
                # The chosen one is listed but won't open (HeyClicky falls back the same way).
                logger.warning("Couldn't open the selected microphone (%s); using the Windows default", type(error).__name__)
                self._open_stream(None)
            self.opened_at = time.monotonic()
        except sounddevice.PortAudioError as error:
            self.input_stream = None
            raise MicrophoneUnavailableError(
                "Could not open the microphone. Check Windows Settings > Privacy & security > "
                f"Microphone > 'Let desktop apps access your microphone'. ({error})"
            ) from error

    def _open_raw_stream(self) -> bool:
        """The Windows default microphone in raw mode. False if that isn't possible here."""
        try:
            wasapi_host_api = next(host_api for host_api in sounddevice.query_hostapis() if "WASAPI" in host_api["name"])
            device_index = wasapi_host_api["default_input_device"]
            device = sounddevice.query_devices(device_index)
            sample_rate = int(device["default_samplerate"])
            wasapi_settings = sounddevice.WasapiSettings()
            wasapi_settings._streaminfo.streamOption = WASAPI_STREAM_OPTION_RAW
            self.raw_microphone_conditioner = RawMicrophoneConditioner(sample_rate)
            # All channels, not mono: asking for one can give only the channel with no microphone on it.
            input_stream = sounddevice.InputStream(
                samplerate=sample_rate,
                channels=min(2, device["max_input_channels"]),
                dtype="float32",
                blocksize=sample_rate // 20,
                device=device_index,
                extra_settings=wasapi_settings,
                callback=self._handle_raw_audio_block,
            )
            input_stream.start()
        except (StopIteration, ValueError, AttributeError, sounddevice.PortAudioError) as error:
            logger.warning("Raw microphone unavailable (%s); using the normal route", type(error).__name__)
            return False
        self.input_stream = input_stream
        logger.info("Microphone: raw mode, %d Hz", sample_rate)
        return True

    def _open_stream(self, device_index: int | None) -> None:
        self.input_stream = sounddevice.RawInputStream(
            samplerate=MICROPHONE_SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=MICROPHONE_CHUNK_FRAME_COUNT,
            device=device_index,
            callback=self._handle_audio_block,
        )
        self.input_stream.start()

    def stop(self) -> None:
        if self.input_stream is None:
            return
        try:
            self.input_stream.stop()
            self.input_stream.close()
        finally:
            self.input_stream = None
            self.opened_at = None
            self.on_audio_power_level(0.0)

    def _handle_raw_audio_block(self, input_data, frame_count, time_info, status_flags) -> None:
        for chunk_bytes in self.raw_microphone_conditioner.process(input_data):
            self._handle_audio_block(chunk_bytes, MICROPHONE_CHUNK_FRAME_COUNT, time_info, status_flags)

    def _handle_audio_block(self, input_data, frame_count, time_info, status_flags) -> None:
        # Runs on PortAudio's audio thread: keep it short, no UI work here.
        # The callback runs just after the block was recorded; labelling the block
        # by this moment (slightly late) keeps the echo canceller's reference ahead of its echo.
        current_time = time.monotonic()
        capture_start_time = current_time - frame_count / MICROPHONE_SAMPLE_RATE
        previous_chunk_time, self.last_chunk_time = self.last_chunk_time, current_time
        if previous_chunk_time is not None and current_time - previous_chunk_time > AUDIO_PAUSE_SECONDS:
            if self.on_audio_paused is not None:
                self.on_audio_paused(current_time - previous_chunk_time)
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
