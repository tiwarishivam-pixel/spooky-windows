"""
Speaks a message with the built-in Windows voice (SAPI) when ElevenLabs or
Claude fails. Replaces NSSpeechSynthesizer in the macOS version.
"""

import logging
import threading

logger = logging.getLogger(__name__)

# Two failures close together (for example one per question) would otherwise
# talk over each other. Holding this lock makes them queue up instead.
system_voice_speaking_lock = threading.Lock()


def speak_with_windows_system_voice(utterance: str) -> None:
    def speak_on_background_thread() -> None:
        try:
            # SAPI is a COM component, and COM must be initialised on each thread that uses it.
            # SpVoice is used directly rather than through pyttsx3, because pyttsx3.init()
            # returns one cached engine for every thread, and a second runAndWait() on it
            # while the first is still speaking raises "run loop already started".
            import comtypes
            import comtypes.client

            with system_voice_speaking_lock:
                comtypes.CoInitialize()
                try:
                    windows_speech_voice = comtypes.client.CreateObject("SAPI.SpVoice")
                    windows_speech_voice.Speak(utterance)
                finally:
                    comtypes.CoUninitialize()
        except Exception:
            logger.exception("Windows system voice fallback failed")

    threading.Thread(target=speak_on_background_thread, name="system-voice", daemon=True).start()
