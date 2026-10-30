"""
Pluggable speech-to-text backends. Port of BuddyTranscriptionProvider.swift.

Every provider hands out one session per push-to-talk press. A session is fed
50 ms PCM16 chunks while the key is held and delivers one final transcript
after request_final_transcript().

Provider choice mirrors the macOS factory: the preferred provider if it is
configured, otherwise the other cloud provider, otherwise the local one
(Apple Speech on macOS, the built-in Windows recogniser here).
"""

import logging
from typing import Callable, Protocol

from spooky.core.app_configuration import AppConfiguration

logger = logging.getLogger(__name__)


class StreamingTranscriptionSession(Protocol):
    def start(self) -> None: ...

    def append_audio_chunk(self, pcm16_audio_bytes: bytes) -> None: ...

    def request_final_transcript(self) -> None: ...

    def cancel(self) -> None: ...


class TranscriptionProvider(Protocol):
    display_name: str

    def prepare_next_session_in_background(self) -> None:
        """Gets ready ahead of time (a token, a connection) so the next session starts sooner."""
        ...

    def create_session(
        self,
        keyterms: list[str],
        on_transcript_update: Callable[[str], None],
        on_final_transcript_ready: Callable[[str], None],
        on_error: Callable[[Exception], None],
    ) -> StreamingTranscriptionSession: ...


def create_transcription_provider(app_configuration: AppConfiguration, spooky_account=None) -> TranscriptionProvider:
    """spooky_account (proxy mode) signs the worker requests for AssemblyAI tokens."""
    # Imported here so a missing optional dependency only matters if that provider is chosen.
    from spooky.voice.transcription.assemblyai_streaming_provider import AssemblyAIStreamingTranscriptionProvider
    from spooky.voice.transcription.openai_upload_provider import OpenAIUploadTranscriptionProvider
    from spooky.voice.transcription.windows_speech_provider import WindowsSpeechTranscriptionProvider

    # Through the worker, AssemblyAI is always available (the worker holds its key).
    is_assemblyai_configured = app_configuration.is_using_worker_proxy or bool(app_configuration.assemblyai_api_key)
    is_openai_configured = bool(app_configuration.openai_api_key)

    if app_configuration.preferred_transcription_provider == "openai":
        preference_order = ["openai", "assemblyai"]
    elif app_configuration.preferred_transcription_provider == "windows":
        preference_order = []
    else:
        preference_order = ["assemblyai", "openai"]

    for provider_name in preference_order:
        if provider_name == "assemblyai" and is_assemblyai_configured:
            return AssemblyAIStreamingTranscriptionProvider(app_configuration, spooky_account)
        if provider_name == "openai" and is_openai_configured:
            return OpenAIUploadTranscriptionProvider(app_configuration)
        logger.warning("Transcription: %s preferred but not configured, falling back", provider_name)

    logger.warning("Transcription: using the built-in Windows speech recogniser")
    return WindowsSpeechTranscriptionProvider()
