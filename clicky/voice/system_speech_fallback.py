"""
Speaks a message with the built-in Windows voice (SAPI) when ElevenLabs or
Claude fails. Replaces NSSpeechSynthesizer in the macOS version.
"""

import logging
import threading

logger = logging.getLogger(__name__)


def speak_with_windows_system_voice(utterance: str) -> None:
    def speak_on_background_thread() -> None:
        try:
            # SAPI is a COM component, and COM must be initialised on each thread that uses it.
            import comtypes
            import pyttsx3

            comtypes.CoInitialize()
            try:
                speech_engine = pyttsx3.init()
                speech_engine.say(utterance)
                speech_engine.runAndWait()
            finally:
                comtypes.CoUninitialize()
        except Exception:
            logger.exception("Windows system voice fallback failed")

    threading.Thread(target=speak_on_background_thread, name="system-voice", daemon=True).start()
