"""Render matching Windows voices into the same playback pipeline as streamed speech."""

import locale
import logging
import re

import numpy as np

from spooky.voice.elevenlabs_tts_client import SynthesizedSpeech

logger = logging.getLogger(__name__)
SCRIPT_LANGUAGES = (
    (r"[\u0900-\u097f]", ("hi", "mr", "ne")),
    (r"[\u0980-\u09ff]", ("bn",)), (r"[\u0a00-\u0a7f]", ("pa",)),
    (r"[\u0a80-\u0aff]", ("gu",)), (r"[\u0b80-\u0bff]", ("ta",)),
    (r"[\u0c00-\u0c7f]", ("te",)), (r"[\u0c80-\u0cff]", ("kn",)),
    (r"[\u0d00-\u0d7f]", ("ml",)), (r"[\u0600-\u06ff]", ("ar", "ur", "fa")),
    (r"[\u0400-\u04ff]", ("ru", "uk", "bg")), (r"[\u3040-\u30ff]", ("ja",)),
    (r"[\uac00-\ud7af]", ("ko",)), (r"[\u4e00-\u9fff]", ("zh", "ja")),
    (r"[\u0e00-\u0e7f]", ("th",)), (r"[\u0370-\u03ff]", ("el",)),
)


def reply_language(text: str, detected: str | None) -> str:
    for pattern, languages in SCRIPT_LANGUAGES:
        if re.search(pattern, text):
            return detected if detected in languages else languages[0]
    return detected or "en"


def _select_voice(voice, language: str) -> bool:
    from comtypes.client import CreateObject

    for engine in ("Speech", "Speech_OneCore"):
        try:
            category = CreateObject("SAPI.SpObjectTokenCategory", dynamic=True)
            category.SetId(rf"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\{engine}\Voices", False)
            tokens = category.EnumerateTokens("", "")
            for index in range(tokens.Count):
                token = tokens.Item(index)
                ids = token.GetAttribute("Language").split(";")
                locales = [locale.windows_locale.get(int(code, 16), "") for code in ids if code]
                if any(name.split("_")[0] == language for name in locales):
                    voice.Voice = token
                    return True
        except Exception as exc:
            logger.debug("Voice catalog unavailable (%s)", type(exc).__name__)
    return False


def _render(text: str, language: str, speed: float) -> np.ndarray | None:
    import comtypes
    from comtypes.client import CreateObject

    comtypes.CoInitialize()
    try:
        voice = CreateObject("SAPI.SpVoice", dynamic=True)
        if not _select_voice(voice, language):
            return None
        stream = CreateObject("SAPI.SpMemoryStream", dynamic=True)
        stream.Format.Type = 22  # SAFT22kHz16BitMono
        voice.AllowAudioOutputFormatChangesOnNextSet = False
        voice.AudioOutputStream = stream
        voice.Rate = max(-5, min(5, round(10 * (speed - 1))))
        voice.Speak(text, 16)  # SVSFIsNotXML. Never interpret generated speech as markup.
        return np.frombuffer(bytes(stream.GetData()), dtype="<i2")
    finally:
        comtypes.CoUninitialize()


def synthesize_locally(text: str, language: str | None, speed: float) -> SynthesizedSpeech:
    try:
        samples = _render(text, reply_language(text, language), speed)
        if samples is not None and samples.size:
            # SAPI provides no character alignment here. SpeechTiming interpolates over actual audio.
            return SynthesizedSpeech(samples, len(text), ())
    except Exception as exc:
        logger.warning("Windows voice unavailable (%s)", type(exc).__name__)
    # Keep the text and drawings visible at reading speed without playing the wrong voice.
    return SynthesizedSpeech(np.zeros(0, dtype=np.int16), len(text), (), caption_seconds=max(2.0, len(text) / 14))
