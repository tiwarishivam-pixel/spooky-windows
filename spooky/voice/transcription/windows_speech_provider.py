"""
Local fallback speech-to-text using the speech recogniser built into Windows.
Windows stand-in for AppleSpeechTranscriptionProvider.swift.

Needs no API key, but Windows only allows dictation when
Settings > Privacy & security > Speech > "Online speech recognition" is on.
The recogniser opens the microphone itself, so the audio chunks we are fed
are ignored (MicrophoneCapture still runs to drive the waveform).
"""

import asyncio
import logging
import threading
from typing import Callable

logger = logging.getLogger(__name__)

SPEECH_PRIVACY_HINT = (
    "Windows speech recognition is off. Turn on Settings > Privacy & security > Speech > "
    "Online speech recognition, or add an ASSEMBLYAI_API_KEY to .env."
)

# Time to let the last recognised phrase arrive after the session stops.
FINAL_RESULT_SETTLE_SECONDS = 0.4


class WindowsSpeechTranscriptionError(Exception):
    pass


class WindowsSpeechTranscriptionProvider:
    display_name = "Windows Speech"

    def prepare_next_session_in_background(self) -> None:
        pass  # nothing to prepare

    def create_session(
        self,
        keyterms: list[str],
        on_transcript_update: Callable[[str], None],
        on_final_transcript_ready: Callable[[str], None],
        on_error: Callable[[Exception], None],
    ) -> "WindowsSpeechTranscriptionSession":
        return WindowsSpeechTranscriptionSession(on_transcript_update, on_final_transcript_ready, on_error)


class WindowsSpeechTranscriptionSession:
    def __init__(
        self,
        on_transcript_update: Callable[[str], None],
        on_final_transcript_ready: Callable[[str], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        self.on_transcript_update = on_transcript_update
        self.on_final_transcript_ready = on_final_transcript_ready
        self.on_error = on_error
        self.recognised_phrases: list[str] = []
        self.event_loop: asyncio.AbstractEventLoop | None = None
        self.stop_requested_event: asyncio.Event | None = None
        self.loop_ready_event = threading.Event()
        self.is_cancelled = False

    def start(self) -> None:
        threading.Thread(target=self._run_recognition_loop, name="windows-speech", daemon=True).start()

    def append_audio_chunk(self, pcm16_audio_bytes: bytes) -> None:
        pass  # the Windows recogniser listens to the microphone on its own

    def request_final_transcript(self) -> None:
        self._request_stop()

    def cancel(self) -> None:
        self.is_cancelled = True
        self._request_stop()

    def _request_stop(self) -> None:
        self.loop_ready_event.wait(timeout=5)
        if self.event_loop is None or self.stop_requested_event is None:
            return
        try:
            self.event_loop.call_soon_threadsafe(self.stop_requested_event.set)
        except RuntimeError:
            pass  # the session already ended (for example it failed to start)

    def _run_recognition_loop(self) -> None:
        try:
            asyncio.run(self._recognise_until_stopped())
        except Exception as error:
            if "privacy policy" in str(error).lower():
                error = WindowsSpeechTranscriptionError(SPEECH_PRIVACY_HINT)
            logger.error("Windows speech recognition failed (%s)", type(error).__name__)
            if not self.is_cancelled:
                self.on_error(error)
        finally:
            self.loop_ready_event.set()

    async def _recognise_until_stopped(self) -> None:
        from winrt.windows.media.speechrecognition import (
            SpeechRecognitionResultStatus,
            SpeechRecognitionScenario,
            SpeechRecognitionTopicConstraint,
            SpeechRecognizer,
        )

        self.event_loop = asyncio.get_running_loop()
        self.stop_requested_event = asyncio.Event()
        self.loop_ready_event.set()

        speech_recognizer = SpeechRecognizer()
        speech_recognizer.constraints.append(
            SpeechRecognitionTopicConstraint(SpeechRecognitionScenario.DICTATION, "dictation")
        )
        compilation_result = await speech_recognizer.compile_constraints_async()
        if compilation_result.status != SpeechRecognitionResultStatus.SUCCESS:
            raise WindowsSpeechTranscriptionError(f"{SPEECH_PRIVACY_HINT} (status {compilation_result.status})")

        def handle_result_generated(recognition_session, result_event_arguments) -> None:
            recognised_text = result_event_arguments.result.text.strip()
            if recognised_text:
                self.recognised_phrases.append(recognised_text)
                self.on_transcript_update(" ".join(self.recognised_phrases))

        continuous_session = speech_recognizer.continuous_recognition_session
        continuous_session.add_result_generated(handle_result_generated)
        await continuous_session.start_async()

        await self.stop_requested_event.wait()
        try:
            await continuous_session.stop_async()
        except Exception as error:
            logger.debug("Stopping Windows speech session (%s)", type(error).__name__)
        await asyncio.sleep(FINAL_RESULT_SETTLE_SECONDS)
        speech_recognizer.close()

        if not self.is_cancelled:
            self.on_final_transcript_ready(" ".join(self.recognised_phrases))
