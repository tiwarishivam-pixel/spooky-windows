"""
The small offline English model that the "hey spooky" spotter runs on
(Vosk's vosk-model-small-en-us-0.15, Apache-2.0, 41 MB).

Users never set it up. An installer can bundle it next to the app (in
models/); otherwise Spooky downloads it once, in the background at first
launch, checks it against a pinned SHA-256 so a tampered or truncated file is
refused, and keeps it under %LOCALAPPDATA%\\SpookyWindows\\models. The zip is
unpacked into a temporary folder and only renamed into place once complete,
so a half-finished download never looks like a model.
"""

import hashlib
import logging
import os
import shutil
import tempfile
import threading
import zipfile
from pathlib import Path

import httpx

from spooky.core.app_configuration import APP_DATA_DIRECTORY, PROJECT_ROOT_DIRECTORY

logger = logging.getLogger(__name__)

WAKE_WORD_MODEL_NAME = "vosk-model-small-en-us-0.15"
DEFAULT_WAKE_WORD_MODEL_URL = f"https://alphacephei.com/vosk/models/{WAKE_WORD_MODEL_NAME}.zip"
# Of the zip at DEFAULT_WAKE_WORD_MODEL_URL. A mirror (SPOOKY_WAKE_WORD_MODEL_URL) must serve the same bytes.
WAKE_WORD_MODEL_SHA256 = "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498"
BUNDLED_MODELS_DIRECTORY = PROJECT_ROOT_DIRECTORY / "models"
CACHED_MODELS_DIRECTORY = APP_DATA_DIRECTORY / "models"
DOWNLOAD_TIMEOUT_SECONDS = 120

# Only one download at a time: the startup download and turning hands-free on may race.
_model_preparation_lock = threading.Lock()


class WakeWordModelError(Exception):
    pass


def looks_like_vosk_model(model_directory: Path) -> bool:
    return (model_directory / "am" / "final.mdl").is_file() and (model_directory / "conf" / "model.conf").is_file()


def find_wake_word_model() -> Path | None:
    """The bundled model if there is one, else the downloaded one, else None."""
    for models_directory in (BUNDLED_MODELS_DIRECTORY, CACHED_MODELS_DIRECTORY):
        model_directory = models_directory / WAKE_WORD_MODEL_NAME
        if looks_like_vosk_model(model_directory):
            return model_directory
    return None


def ensure_wake_word_model(model_url: str) -> Path:
    """Finds the model, downloading it first if needed. Blocks; call it off the main thread."""
    with _model_preparation_lock:
        model_directory = find_wake_word_model()
        if model_directory is not None:
            return model_directory
        logger.info("Downloading the offline \"hey spooky\" model (41 MB, once) from %s", model_url)
        return download_wake_word_model(model_url, CACHED_MODELS_DIRECTORY)


def download_wake_word_model(model_url: str, models_directory: Path) -> Path:
    models_directory.mkdir(parents=True, exist_ok=True)
    zip_path = models_directory / f"{WAKE_WORD_MODEL_NAME}.zip.part"
    try:
        with httpx.stream("GET", model_url, follow_redirects=True, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
            if response.status_code >= 300:
                raise WakeWordModelError(f"Model download failed (HTTP {response.status_code})")
            with open(zip_path, "wb") as zip_file:
                for block in response.iter_bytes(1 << 16):
                    zip_file.write(block)
        return install_wake_word_model_zip(zip_path, models_directory, WAKE_WORD_MODEL_SHA256)
    finally:
        zip_path.unlink(missing_ok=True)


def install_wake_word_model_zip(zip_path: Path, models_directory: Path, expected_sha256: str) -> Path:
    """Checks the zip, unpacks it safely and moves the model into models_directory."""
    if _sha256_of_file(zip_path) != expected_sha256:
        raise WakeWordModelError("The downloaded model doesn't match its expected fingerprint; not using it")
    unpacking_directory = Path(tempfile.mkdtemp(prefix="unpacking-", dir=models_directory))
    try:
        _extract_zip_safely(zip_path, unpacking_directory)
        unpacked_model_directory = unpacking_directory / WAKE_WORD_MODEL_NAME
        if not looks_like_vosk_model(unpacked_model_directory):
            raise WakeWordModelError("The downloaded zip doesn't contain the expected model")
        installed_model_directory = models_directory / WAKE_WORD_MODEL_NAME
        if installed_model_directory.exists():
            shutil.rmtree(installed_model_directory)
        os.replace(unpacked_model_directory, installed_model_directory)
        logger.info("Offline \"hey spooky\" model ready at %s", installed_model_directory)
        return installed_model_directory
    finally:
        shutil.rmtree(unpacking_directory, ignore_errors=True)


def _sha256_of_file(file_path: Path) -> str:
    digest = hashlib.sha256()
    with open(file_path, "rb") as opened_file:
        for block in iter(lambda: opened_file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _extract_zip_safely(zip_path: Path, destination_directory: Path) -> None:
    """Refuses entries that would land outside the destination ("../" or absolute paths)."""
    resolved_destination = destination_directory.resolve()
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.infolist():
            member_destination = (destination_directory / member.filename).resolve()
            if not member_destination.is_relative_to(resolved_destination):
                raise WakeWordModelError(f"Refusing a zip entry outside the model folder: {member.filename}")
        archive.extractall(destination_directory)
