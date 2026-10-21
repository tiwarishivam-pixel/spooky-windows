"""
Text-to-speech through ElevenLabs. Port of ElevenLabsTTSClient.swift.

We ask ElevenLabs for raw 16-bit PCM instead of MP3 so we can play it with
sounddevice directly, with no MP3 decoder (ffmpeg) to install on Windows.

The request goes to the "with timestamps" endpoint, which also returns when
each character is spoken. Drawings use that to appear exactly as their words
are said.
"""

import base64
import logging
import time
from dataclasses import dataclass

import httpx
import numpy
import sounddevice

from spooky.core.app_configuration import AppConfiguration

logger = logging.getLogger(__name__)

ELEVENLABS_MODEL_ID = "eleven_flash_v2_5"
PCM_SAMPLE_RATE = 22050
PCM_OUTPUT_FORMAT = f"pcm_{PCM_SAMPLE_RATE}"


class ElevenLabsTTSError(Exception):
    pass


@dataclass(frozen=True)
class SpeechTiming:
    # time.monotonic() when the audio started playing.
    playback_start_time: float
    duration_seconds: float
    text_length: int
    # Seconds from the start of the audio at which each character of the text
    # begins. Empty if ElevenLabs sent no timings; positions are then estimated.
    character_start_seconds: tuple[float, ...]

    @property
    def playback_end_time(self) -> float:
        return self.playback_start_time + self.duration_seconds

    def seconds_into_speech_for_character(self, character_offset: int) -> float:
        if character_offset <= 0:
            return 0.0
        if self.character_start_seconds:
            if character_offset < len(self.character_start_seconds):
                return self.character_start_seconds[character_offset]
            return self.duration_seconds
        # No timings: assume the words are spread evenly over the clip.
        return self.duration_seconds * min(1.0, character_offset / max(1, self.text_length))


class ElevenLabsTTSClient:
    def __init__(self, app_configuration: AppConfiguration) -> None:
        if app_configuration.is_using_worker_proxy:
            self.tts_url = f"{app_configuration.worker_base_url}/tts-with-timestamps"
            self.request_headers = {}
            if app_configuration.worker_app_secret:
                self.request_headers["x-spooky-app-secret"] = app_configuration.worker_app_secret
        else:
            self.tts_url = (
                f"https://api.elevenlabs.io/v1/text-to-speech/{app_configuration.elevenlabs_voice_id}/with-timestamps"
            )
            self.request_headers = {"xi-api-key": app_configuration.elevenlabs_api_key}

        self.http_client = httpx.Client(timeout=httpx.Timeout(30.0, read=60.0))
        # sounddevice.play is non-blocking, so we track when the clip should end ourselves.
        self.playback_expected_end_time = 0.0

    def speak_text(self, text: str) -> SpeechTiming:
        """Fetches the audio and starts playing it. Returns as soon as playback begins."""
        response = self.http_client.post(
            self.tts_url,
            params={"output_format": PCM_OUTPUT_FORMAT},
            headers=self.request_headers,
            json={
                "text": text,
                "model_id": ELEVENLABS_MODEL_ID,
                "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
            },
        )
        if response.status_code >= 300:
            raise ElevenLabsTTSError(f"TTS API error ({response.status_code}): {response.text[:500]}")

        response_body = response.json()
        pcm_audio_bytes = base64.b64decode(response_body["audio_base64"])
        alignment = response_body.get("alignment") or {}
        character_start_seconds = tuple(alignment.get("character_start_times_seconds") or ())

        pcm_samples = numpy.frombuffer(pcm_audio_bytes, dtype=numpy.int16)
        sounddevice.play(pcm_samples, samplerate=PCM_SAMPLE_RATE)
        playback_start_time = time.monotonic()
        duration_seconds = len(pcm_samples) / PCM_SAMPLE_RATE
        self.playback_expected_end_time = playback_start_time + duration_seconds
        logger.info(
            "ElevenLabs TTS: playing %dKB audio (%.1f s, %d character timings)",
            len(pcm_audio_bytes) // 1024,
            duration_seconds,
            len(character_start_seconds),
        )
        return SpeechTiming(
            playback_start_time=playback_start_time,
            duration_seconds=duration_seconds,
            text_length=len(text),
            character_start_seconds=character_start_seconds,
        )

    @property
    def is_playing(self) -> bool:
        return time.monotonic() < self.playback_expected_end_time

    def stop_playback(self) -> None:
        if self.is_playing:
            sounddevice.stop()
        self.playback_expected_end_time = 0.0
