"""
Hears "hey spooky" on the PC, so hands-free mode only answers when it's spoken to.

A small offline speech recognizer (Vosk) transcribes what the microphone
hears, but only while someone is talking, and nothing it hears leaves the PC.
A turn starts once the words "hey spooky" appear.

It uses the recognizer's full English vocabulary on purpose. Restricted to
just "hey spooky" or "unknown", it heard the phrase in 13 of 24 near misses
("they spoke to me", "hey stupid", "happy spooky season"), because every
sound had to be one or the other. With the whole vocabulary those come out
as the words actually said: none of the 24 triggered, while the real
phrases did, sometimes as "hey spooking" or "a spooky", which the rule below
accepts. The full vocabulary costs about 0.3 s of CPU per second of speech.

Quiet microphones are brought up to a normal speaking level first: some
laptop arrays deliver speech at about 0.001, and at that level "hey spooky"
came out as "a spooky"; boosted, as "hey spooky".
"""

import json
import logging
import re
import threading
from pathlib import Path
from typing import Callable

import numpy

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
# Words that come before "spooky" in the wake phrase, as the recognizer writes them.
WAKE_GREETINGS = {"hey", "hi", "hay", "okay", "ok"}
# Speech is boosted towards this RMS level (-1..1), by at most MAXIMUM_GAIN, and never turned down.
TARGET_SPEECH_LEVEL = 0.05
MAXIMUM_GAIN = 40.0
# Where the wake phrase starts in a transcript, so words said before it can be dropped.
# Sounds that don't start a question ("hey spooky... um").
WORDS_THAT_DONT_START_A_QUESTION = {"um", "umm", "uh", "uhh", "hmm", "hm", "mm", "mhm", "ah", "oh", "er", "erm", "the", "huh"}
WAKE_PHRASE_IN_TRANSCRIPT = re.compile(r"\b(?:hey|hi|hay|okay|ok)\b[\s,.!?-]*spook", re.IGNORECASE)


def contains_wake_phrase(recognized_text: str) -> bool:
    """
    "hey spooky" (or hi, hay, okay, ok, and any word starting with "spook")
    anywhere in the utterance. "a spooky" only counts as its first two words,
    where it is usually a clipped "hey": "what a spooky coincidence" must not.
    """
    words = recognized_text.lower().split()
    for word_index in range(1, len(words)):
        if words[word_index].startswith("spook") and words[word_index - 1] in WAKE_GREETINGS:
            return True
    return len(words) >= 2 and words[0] == "a" and words[1].startswith("spook")


def words_after_wake_phrase(recognized_text: str) -> list[str]:
    """What was said after the last "hey spooky" ([] if nothing yet, or no wake phrase)."""
    words = recognized_text.lower().split()
    for word_index in range(len(words) - 1, -1, -1):
        if not words[word_index].startswith("spook"):
            continue
        if word_index >= 1 and words[word_index - 1] in WAKE_GREETINGS:
            return words[word_index + 1 :]
        if word_index == 1 and words[0] == "a":
            return words[word_index + 1 :]
    return []


def is_only_wake_phrase(transcript: str) -> bool:
    """A transcript like "Hey, Spooky." with no question after it (they called, then said nothing)."""
    words_without_punctuation = re.sub(r"[^\w\s']", " ", transcript)
    return contains_wake_phrase(words_without_punctuation) and not any(
        word not in WORDS_THAT_DONT_START_A_QUESTION for word in words_after_wake_phrase(words_without_punctuation)
    )


def text_from_wake_phrase(transcript: str) -> str:
    """The transcript from the last wake phrase on, dropping background words heard before it."""
    wake_phrase_matches = list(WAKE_PHRASE_IN_TRANSCRIPT.finditer(transcript))
    if not wake_phrase_matches:
        return transcript
    return transcript[wake_phrase_matches[-1].start() :].strip()


class WakeWordSpotter:
    """
    Load once (in the background), then feed it 16 kHz PCM16 chunks from one
    thread. reset() before each new stretch of speech.
    """

    def __init__(self) -> None:
        self.recognizer = None
        self.is_loading = False
        self.loading_lock = threading.Lock()
        # The loudest speech heard in this stretch, which sets the boost.
        self.loudest_speech_level = 0.0
        # Everything recognized since the last reset: finished utterances, then the one in progress.
        self.finished_text_since_reset = ""
        self.text_in_progress = ""

    @property
    def is_ready(self) -> bool:
        return self.recognizer is not None

    def load(self, model_directory: Path) -> None:
        from vosk import KaldiRecognizer, Model, SetLogLevel

        SetLogLevel(-1)  # the recognizer is chatty on stderr
        model = Model(str(model_directory))
        # Assigned last, so the audio side only ever sees a complete recognizer.
        self.recognizer = KaldiRecognizer(model, SAMPLE_RATE)
        logger.info("\"hey spooky\" spotter ready")

    def prepare_in_background(
        self,
        find_or_download_model: Callable[[], Path],
        on_ready: Callable[[], None],
        on_failed: Callable[[Exception], None],
    ) -> None:
        """Finds (or downloads) the model and loads it on a thread; one attempt at a time."""
        with self.loading_lock:
            if self.is_ready or self.is_loading:
                return
            self.is_loading = True

        def prepare() -> None:
            try:
                self.load(find_or_download_model())
                on_ready()
            except Exception as error:
                logger.exception("Couldn't prepare the \"hey spooky\" spotter")
                on_failed(error)
            finally:
                with self.loading_lock:
                    self.is_loading = False

        threading.Thread(target=prepare, name="wake-word-model", daemon=True).start()

    def reset(self, speech_level_hint: float = 0.0) -> None:
        """
        speech_level_hint: how loud the speech about to be fed is, if known. The boost is
        set from it rather than from the silence that may come first, which it would inflate.
        """
        self.loudest_speech_level = speech_level_hint
        self.finished_text_since_reset = ""
        self.text_in_progress = ""
        if self.recognizer is not None:
            # Reset alone keeps the audio the decoder hasn't got to yet, so the next stretch
            # would begin with old words, and "a spooky" only counts as the first two words.
            self.recognizer.FinalResult()
            self.recognizer.Reset()

    @property
    def text_heard_since_reset(self) -> str:
        return f"{self.finished_text_since_reset} {self.text_in_progress}".strip()

    def has_heard_words_after_wake_phrase(self) -> bool:
        """After the wake phrase: has the question started, or did they say "hey spooky" and pause?"""
        return any(word not in WORDS_THAT_DONT_START_A_QUESTION for word in words_after_wake_phrase(self.text_heard_since_reset))

    def accept_chunk(self, pcm16_audio_bytes: bytes) -> bool:
        """True once the wake phrase is in what has been heard since the last reset or pause."""
        if self.recognizer is None:
            return False
        samples = numpy.frombuffer(pcm16_audio_bytes, dtype=numpy.int16).astype(numpy.float32)
        chunk_level = float(numpy.sqrt(numpy.mean(samples * samples))) / 32768.0 if len(samples) else 0.0
        self.loudest_speech_level = max(self.loudest_speech_level, chunk_level)
        gain = min(MAXIMUM_GAIN, max(1.0, TARGET_SPEECH_LEVEL / max(self.loudest_speech_level, 1e-6)))
        if gain > 1.0:
            pcm16_audio_bytes = numpy.clip(samples * gain, -32768, 32767).astype(numpy.int16).tobytes()
        if self.recognizer.AcceptWaveform(pcm16_audio_bytes):
            # A pause ended the utterance: this is its final text, and the next utterance starts fresh.
            recognized_text = json.loads(self.recognizer.Result()).get("text", "")
            self.finished_text_since_reset = f"{self.finished_text_since_reset} {recognized_text}".strip()
            self.text_in_progress = ""
        else:
            recognized_text = json.loads(self.recognizer.PartialResult()).get("partial", "")
            self.text_in_progress = recognized_text
        return contains_wake_phrase(recognized_text)
