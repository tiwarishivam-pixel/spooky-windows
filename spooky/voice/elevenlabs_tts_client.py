"""
Text-to-speech through ElevenLabs. Port of ElevenLabsTTSClient.swift.

We ask ElevenLabs for raw 16-bit PCM instead of MP3 so we can play it with
sounddevice directly, with no MP3 decoder (ffmpeg) to install on Windows.
"""

import logging
import time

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


class ElevenLabsTTSClient:
    def __init__(self, app_configuration: AppConfiguration) -> None:
        if app_configuration.is_using_worker_proxy:
            self.tts_url = f"{app_configuration.worker_base_url}/tts"
            self.request_headers = {}
            if app_configuration.worker_app_secret:
                self.request_headers["x-spooky-app-secret"] = app_configuration.worker_app_secret
        else:
            self.tts_url = (
                f"https://api.elevenlabs.io/v1/text-to-speech/{app_configuration.elevenlabs_voice_id}"
            )
            self.request_headers = {"xi-api-key": app_configuration.elevenlabs_api_key}

        self.http_client = httpx.Client(timeout=httpx.Timeout(30.0, read=60.0))
        # sounddevice.play is non-blocking, so we track when the clip should end ourselves.
        self.playback_expected_end_time = 0.0

    def speak_text(self, text: str) -> None:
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

        pcm_samples = numpy.frombuffer(response.content, dtype=numpy.int16)
        sounddevice.play(pcm_samples, samplerate=PCM_SAMPLE_RATE)
        self.playback_expected_end_time = time.monotonic() + len(pcm_samples) / PCM_SAMPLE_RATE
        logger.info("ElevenLabs TTS: playing %dKB audio", len(response.content) // 1024)

    @property
    def is_playing(self) -> bool:
        return time.monotonic() < self.playback_expected_end_time

    def stop_playback(self) -> None:
        if self.is_playing:
            sounddevice.stop()
        self.playback_expected_end_time = 0.0
