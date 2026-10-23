"""
Upload-based speech-to-text through OpenAI. Port of OpenAIAudioTranscriptionProvider.swift.

Buffers the push-to-talk audio locally and uploads it as one WAV file when the
key is released. Slower than AssemblyAI's live stream, but a useful fallback.
Like the original, this talks to OpenAI directly with OPENAI_API_KEY (the
Cloudflare worker has no OpenAI route).
"""

import io
import logging
import threading
import wave
from typing import Callable

import httpx

from spooky.core.app_configuration import AppConfiguration
from spooky.voice.microphone_capture import MICROPHONE_SAMPLE_RATE

logger = logging.getLogger(__name__)

OPENAI_TRANSCRIPTION_URL = "https://api.openai.com/v1/audio/transcriptions"


class OpenAITranscriptionError(Exception):
    pass


def build_wav_file_bytes(pcm16_audio_bytes: bytes) -> bytes:
    wav_buffer = io.BytesIO()
    with wave.open(wav_buffer, "wb") as wav_writer:
        wav_writer.setnchannels(1)
        wav_writer.setsampwidth(2)
        wav_writer.setframerate(MICROPHONE_SAMPLE_RATE)
        wav_writer.writeframes(pcm16_audio_bytes)
    return wav_buffer.getvalue()


class OpenAIUploadTranscriptionProvider:
    display_name = "OpenAI"

    def __init__(self, app_configuration: AppConfiguration) -> None:
        self.app_configuration = app_configuration

    def prepare_next_session_in_background(self) -> None:
        pass  # nothing to prepare

    def create_session(
        self,
        keyterms: list[str],
        on_transcript_update: Callable[[str], None],
        on_final_transcript_ready: Callable[[str], None],
        on_error: Callable[[Exception], None],
    ) -> "OpenAIUploadTranscriptionSession":
        return OpenAIUploadTranscriptionSession(
            self.app_configuration, keyterms, on_final_transcript_ready, on_error
        )


class OpenAIUploadTranscriptionSession:
    def __init__(
        self,
        app_configuration: AppConfiguration,
        keyterms: list[str],
        on_final_transcript_ready: Callable[[str], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        self.app_configuration = app_configuration
        self.keyterms = keyterms
        self.on_final_transcript_ready = on_final_transcript_ready
        self.on_error = on_error
        self.recorded_audio_chunks: list[bytes] = []
        self.state_lock = threading.Lock()
        self.is_cancelled = False
        self.has_requested_final_transcript = False

    def start(self) -> None:
        pass  # nothing to open: audio is buffered until the key is released

    def append_audio_chunk(self, pcm16_audio_bytes: bytes) -> None:
        with self.state_lock:
            if not self.has_requested_final_transcript and not self.is_cancelled:
                self.recorded_audio_chunks.append(pcm16_audio_bytes)

    def request_final_transcript(self) -> None:
        with self.state_lock:
            if self.has_requested_final_transcript:
                return
            self.has_requested_final_transcript = True
            recorded_audio_bytes = b"".join(self.recorded_audio_chunks)
        threading.Thread(
            target=self._upload_and_deliver, args=(recorded_audio_bytes,), name="openai-transcribe", daemon=True
        ).start()

    def cancel(self) -> None:
        with self.state_lock:
            self.is_cancelled = True
            self.recorded_audio_chunks.clear()

    def _upload_and_deliver(self, recorded_audio_bytes: bytes) -> None:
        if not recorded_audio_bytes:
            self.on_final_transcript_ready("")
            return
        try:
            form_fields = {
                "model": self.app_configuration.openai_transcription_model,
                "language": "en",
                "response_format": "json",
            }
            if self.keyterms:
                form_fields["prompt"] = "Vocabulary: " + ", ".join(self.keyterms)
            response = httpx.post(
                OPENAI_TRANSCRIPTION_URL,
                headers={"Authorization": f"Bearer {self.app_configuration.openai_api_key}"},
                data=form_fields,
                files={"file": ("voice-input.wav", build_wav_file_bytes(recorded_audio_bytes), "audio/wav")},
                timeout=60,
            )
            if response.status_code >= 300:
                raise OpenAITranscriptionError(
                    f"OpenAI transcription failed (HTTP {response.status_code}): {response.text[:300]}"
                )
            transcript_text = response.json().get("text", "")
        except Exception as error:
            if not self.is_cancelled:
                self.on_error(error)
            return
        if not self.is_cancelled:
            self.on_final_transcript_ready(transcript_text)
