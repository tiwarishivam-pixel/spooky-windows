"""CPU transcription. Only the explicit install action may fetch model files."""

import logging
import sys
import threading
from pathlib import Path

import numpy as np

from spooky.core.app_configuration import APP_DATA_DIRECTORY

MODEL_REVISION = "536b0662742c02347bc0e980a01041f333bce120"
MODEL_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
LANGUAGE_OPTIONS = [
    (None, "Detect automatically"), ("hi", "Hindi / Hinglish"), ("en", "English"),
    ("bn", "Bengali"), ("ta", "Tamil"), ("te", "Telugu"), ("mr", "Marathi"),
    ("gu", "Gujarati"), ("pa", "Punjabi"), ("ur", "Urdu"), ("kn", "Kannada"),
    ("ml", "Malayalam"), ("es", "Spanish"), ("fr", "French"), ("de", "German"),
    ("pt", "Portuguese"), ("it", "Italian"), ("ar", "Arabic"), ("zh", "Chinese"),
    ("ja", "Japanese"), ("ko", "Korean"), ("ru", "Russian"),
]
logger = logging.getLogger(__name__)


def prepare_model_download() -> None:
    # Windowed builds have no stderr. The Hub creates multiple progress
    # bars before the first file, even when the listing is already cached.
    if sys.stderr is None:
        from huggingface_hub.utils import disable_progress_bars

        disable_progress_bars()


def prepare_audio(pcm: bytes) -> np.ndarray:
    """Lift quiet speech without raising digital silence or clipping transients."""
    audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    if len(audio) < 1600:
        return np.empty(0, dtype=np.float32)
    audio -= audio.mean()
    frames = audio[:len(audio) // 800 * 800].reshape(-1, 800)
    levels = np.sqrt(np.mean(frames * frames, axis=1))
    if np.count_nonzero(levels >= 0.00025) < 2:
        return np.empty(0, dtype=np.float32)
    voiced = float(np.percentile(levels[levels >= 0.00025], 85))
    gain = min(64.0, 0.97 / float(np.max(np.abs(audio))), 0.06 / voiced)
    return audio * max(1.0, gain)


class LocalWhisperProvider:
    display_name = "Whisper · local"

    def __init__(self, directory: Path = APP_DATA_DIRECTORY / "models" / "whisper-small"):
        self.directory = directory
        self.language = None
        self._model = None
        self._lock = threading.Lock()
        self._warming = threading.Event()
        self._preference = directory.parent / "speech-language.txt"
        try:
            saved = self._preference.read_text("ascii")
            if saved in dict(LANGUAGE_OPTIONS):
                self.language = saved
        except (OSError, UnicodeError):
            pass

    def set_language(self, language: str | None) -> None:
        if language not in dict(LANGUAGE_OPTIONS):
            raise ValueError("Unknown language")
        self.language = language
        self.directory.parent.mkdir(parents=True, exist_ok=True)
        self._preference.write_text(language or "", encoding="ascii")

    @property
    def is_installed(self) -> bool:
        return (self.directory / ".ready").is_file() and all(
            (self.directory / name).is_file() for name in MODEL_FILES
        )

    def install(self) -> None:
        from huggingface_hub import snapshot_download

        with self._lock:
            stage = "download"
            try:
                prepare_model_download()
                snapshot_download(
                    repo_id="Systran/faster-whisper-small", revision=MODEL_REVISION,
                    local_dir=str(self.directory), allow_patterns=list(MODEL_FILES), token=False,
                )
                stage = "load"
                self._model = self._load()
                (self.directory / ".ready").write_text(MODEL_REVISION, encoding="ascii")
            except Exception as error:
                logger.warning("Speech model %s failed (%s)", stage, type(error).__name__)
                raise

    def _load(self):
        from faster_whisper import WhisperModel

        if not all((self.directory / name).is_file() for name in MODEL_FILES):
            raise RuntimeError("Incomplete speech model. Download it again in the Spooky panel.")
        return WhisperModel(str(self.directory), device="cpu", compute_type="int8", local_files_only=True)

    def _get_model(self):
        with self._lock:
            if not self.is_installed:
                raise RuntimeError("Download the speech model in the Spooky panel first.")
            if self._model is None:
                self._model = self._load()
            return self._model

    def prepare_next_session_in_background(self) -> None:
        if not self.is_installed or self._model is not None or self._warming.is_set():
            return
        self._warming.set()

        def prepare():
            try:
                self._get_model()
            except Exception as error:
                logger.warning("Local speech unavailable (%s)", type(error).__name__)
                (self.directory / ".ready").unlink(missing_ok=True)
            finally:
                self._warming.clear()

        threading.Thread(target=prepare, name="whisper-warmup", daemon=True).start()

    def create_session(self, keyterms, on_transcript_update, on_final_transcript_ready, on_error):
        return LocalSession(self, on_final_transcript_ready, on_error)


class LocalSession:
    def __init__(self, provider, ready, error):
        self.provider, self.ready, self.error = provider, ready, error
        self.language = provider.language
        self._audio = bytearray()
        self._lock = threading.Lock()
        self._finished = False
        self._cancelled = threading.Event()

    def start(self):
        self.provider.prepare_next_session_in_background()

    def append_audio_chunk(self, pcm16_audio_bytes):
        with self._lock:
            if not self._finished:
                self._audio.extend(pcm16_audio_bytes)

    def request_final_transcript(self):
        with self._lock:
            if self._finished:
                return
            self._finished = True
            pcm = bytes(self._audio)
            self._audio.clear()
        threading.Thread(target=self._transcribe, args=(pcm,), name="whisper-transcribe", daemon=True).start()

    def _transcribe(self, pcm):
        try:
            audio = prepare_audio(pcm)
            parts = []
            if audio.size and not self._cancelled.is_set():
                model = self.provider._get_model()
                segments, info = model.transcribe(
                    audio, language=self.language, task="transcribe", beam_size=1, temperature=0,
                    condition_on_previous_text=False, vad_filter=True,
                    vad_parameters={"threshold": 0.32, "min_silence_duration_ms": 650, "speech_pad_ms": 300},
                )
                self.language = info.language
                for segment in segments:
                    if self._cancelled.is_set():
                        return
                    if segment.no_speech_prob < 0.6 or segment.avg_logprob > -0.5:
                        parts.append(segment.text)
        except Exception as exc:
            if not self._cancelled.is_set():
                logger.warning("Local transcription failed (%s)", type(exc).__name__)
                self.error(RuntimeError("Check the local speech model in the Spooky panel."))
            return
        if not self._cancelled.is_set():
            self.ready("".join(parts).strip())

    def cancel(self):
        self._cancelled.set()
        with self._lock:
            self._finished = True
            self._audio.clear()
