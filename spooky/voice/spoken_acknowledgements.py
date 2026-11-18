"""
Short spoken acknowledgements ("okay, one sec") that fill the wait while
Claude looks at the screen, the way HeyClicky acknowledges you before a
deeper answer. Spooky's answers take a few seconds to start; hearing
something within a second makes it feel like it heard you straight away.

They're synthesized once in Spooky's own voice and kept on disk, so after the
first launch they cost nothing and are ready instantly.
"""

import hashlib
import logging
import random
import threading

import numpy

from spooky.core.app_configuration import APP_DATA_DIRECTORY
from spooky.voice.elevenlabs_tts_client import ELEVENLABS_MODEL_ID, ElevenLabsTTSClient, SynthesizedSpeech

logger = logging.getLogger(__name__)

# Kept short: the answer waits for the acknowledgement to finish before it starts.
ACKNOWLEDGEMENT_PHRASES = (
    "okay, one sec.",
    "mm, let me look.",
    "let's see.",
    "sure, looking.",
    "one moment.",
)
CACHE_DIRECTORY = APP_DATA_DIRECTORY / "acknowledgements"


class SpokenAcknowledgements:
    def __init__(self, tts_client: ElevenLabsTTSClient) -> None:
        self.tts_client = tts_client
        self.ready_clips: list[SynthesizedSpeech] = []
        self.ready_clips_lock = threading.Lock()
        self.last_picked_clip: SynthesizedSpeech | None = None

    def prepare_in_background(self) -> None:
        # Starts over: after a voice change the old clips would be in the wrong voice.
        with self.ready_clips_lock:
            self.ready_clips = []
            self.last_picked_clip = None
        threading.Thread(target=self._load_or_synthesize_all, name="acknowledgements", daemon=True).start()

    def pick(self) -> SynthesizedSpeech | None:
        """A random clip, never the same one twice in a row. None until they're ready."""
        with self.ready_clips_lock:
            candidates = [clip for clip in self.ready_clips if clip is not self.last_picked_clip] or self.ready_clips
            if not candidates:
                return None
            self.last_picked_clip = random.choice(candidates)
            return self.last_picked_clip

    def _load_or_synthesize_all(self) -> None:
        for phrase in ACKNOWLEDGEMENT_PHRASES:
            # The voice is part of the key, so changing voices makes new clips.
            cache_key = hashlib.sha1(f"{self.tts_client.voice_identity}|{ELEVENLABS_MODEL_ID}|{phrase}".encode()).hexdigest()[:20]
            cache_file_path = CACHE_DIRECTORY / f"{cache_key}.npy"
            try:
                if cache_file_path.exists():
                    pcm_samples = numpy.load(cache_file_path)
                else:
                    pcm_samples = self.tts_client.synthesize(phrase).pcm_samples
                    CACHE_DIRECTORY.mkdir(parents=True, exist_ok=True)
                    numpy.save(cache_file_path, pcm_samples)
            except Exception as error:
                logger.warning("Could not prepare an acknowledgement (%s)", type(error).__name__)
                continue
            with self.ready_clips_lock:
                self.ready_clips.append(
                    SynthesizedSpeech(pcm_samples=pcm_samples, text_length=len(phrase), character_start_seconds=())
                )
        logger.info("Spoken acknowledgements ready: %d", len(self.ready_clips))
