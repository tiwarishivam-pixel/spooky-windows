"""Release authentication and staging. No API key, machine ID or screen data is sent."""

import base64
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import httpx

from spooky import __version__

RELEASES = "https://github.com/tiwarishivam-pixel/spooky-releases/releases"
FEED = f"{RELEASES}/latest/download/update.json"
PUBLIC_KEY = "RUNTMSAAAACEFhEq8PwGNLGJ2OELZxQcyHk3aOr75lGsQh60SmAcgJaJVrobsWP13FATYsYMg+49lYOLZVnR22SNi+x0+jA3"
ALLOWED_HOSTS = {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


def installed_copy() -> bool:
    return bool(getattr(sys, "frozen", False) and
                any(Path(sys.executable).parent.glob("unins*.exe")))


def version_tuple(version: str) -> tuple[int, ...]:
    if not re.fullmatch(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}", version):
        raise ValueError("Invalid stable version")
    return tuple(map(int, version.split(".")))


def verify_signature(message: bytes, signature: bytes) -> None:
    """Use Windows CNG for ECDSA P-256, matching scripts/sign_update.ps1."""
    if len(signature) != 64:
        raise ValueError("Invalid signature length")
    bcrypt = ctypes.WinDLL("bcrypt.dll")
    algorithm = ctypes.c_void_p()
    key = ctypes.c_void_p()
    public_blob = base64.b64decode(PUBLIC_KEY)
    digest = hashlib.sha256(message).digest()
    if bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(algorithm), "ECDSA_P256", None, 0):
        raise OSError("Cannot open Windows signature provider")
    try:
        if bcrypt.BCryptImportKeyPair(algorithm, None, "ECCPUBLICBLOB", ctypes.byref(key),
                                      public_blob, len(public_blob), 0):
            raise OSError("Cannot load release key")
        try:
            if bcrypt.BCryptVerifySignature(key, None, digest, len(digest), signature, len(signature), 0):
                raise ValueError("Update signature mismatch")
        finally:
            bcrypt.BCryptDestroyKey(key)
    finally:
        bcrypt.BCryptCloseAlgorithmProvider(algorithm, 0)


@dataclass(frozen=True)
class Release:
    version: str
    size: int
    sha256: str

    @property
    def url(self) -> str:
        return f"{RELEASES}/download/v{self.version}/SpookySetup.exe"

    def matches(self, path: Path) -> bool:
        if not path.is_file() or path.stat().st_size != self.size:
            return False
        with path.open("rb") as installer:
            return hashlib.file_digest(installer, "sha256").hexdigest() == self.sha256


def read_release(data: bytes) -> Release:
    manifest = json.loads(data)
    release = Release(manifest["version"], manifest["size"], manifest["sha256"])
    version_tuple(release.version)
    if type(release.size) is not int or not 0 < release.size <= 512 * 1024**2:
        raise ValueError("Invalid installer size")
    if not re.fullmatch("[0-9a-f]{64}", release.sha256):
        raise ValueError("Invalid installer digest")
    message = f"SpookySetup.exe\n{release.version}\n{release.size}\n{release.sha256}"
    verify_signature(message.encode("ascii"), base64.b64decode(manifest["signature"], validate=True))
    return release


def _check_origin(request: httpx.Request) -> None:
    # The event hook runs before each request, including redirects to signed release assets.
    if request.url.scheme != "https" or request.url.host not in ALLOWED_HOSTS or request.url.port:
        raise ValueError("Unexpected update host")


def _chunks(client: httpx.Client, url: str, limit: int):
    with client.stream("GET", url) as response:
        response.raise_for_status()
        if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
            raise ValueError("Unexpected update response")
        for chunk in response.iter_raw(chunk_size=128 * 1024):
            limit -= len(chunk)
            if limit < 0:
                raise ValueError("Oversized download")
            yield chunk


def stage_release(client: httpx.Client, release: Release, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"SpookySetup-{release.version}.exe"
    if release.matches(destination):
        return destination
    if shutil.disk_usage(directory).free < release.size + 1024**3:
        raise OSError("Insufficient space for update")
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".partial", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        with temporary.open("wb") as output:
            for chunk in _chunks(client, release.url, release.size):
                output.write(chunk)
        if not release.matches(temporary):
            raise ValueError("Incomplete or invalid update")
        temporary.replace(destination)
        return destination
    finally:
        temporary.unlink(missing_ok=True)


def check_for_update(directory: Path) -> tuple[Release, Path] | None:
    directory.mkdir(parents=True, exist_ok=True)
    for previous in directory.iterdir():
        if re.fullmatch(r"SpookySetup-\d+\.\d+\.\d+\.exe|tmp[\w-]+\.partial", previous.name):
            try:
                if previous.suffix == ".partial" or version_tuple(previous.stem.removeprefix("SpookySetup-")) <= version_tuple(__version__):
                    previous.unlink()
            except (OSError, ValueError):
                pass
    with httpx.Client(timeout=30, follow_redirects=True, max_redirects=5,
                      headers={"Accept-Encoding": "identity", "User-Agent": "Spooky-Updater"},
                      event_hooks={"request": [_check_origin]}) as client:
        release = read_release(b"".join(_chunks(client, FEED, 8192)))
        if version_tuple(release.version) <= version_tuple(__version__):
            return None
        return release, stage_release(client, release, directory)


def launch_update(release: Release, installer: Path) -> None:
    if not installed_copy() or version_tuple(release.version) <= version_tuple(__version__):
        raise ValueError("Update not applicable")
    # A staged update can spend hours on disk waiting for an idle moment.
    if not release.matches(installer):
        raise ValueError("Staged installer changed")
    subprocess.Popen(
        [str(installer), "/SP-", "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
         f"/SPOOKYUPDATE={os.getpid()}", f"/DIR={Path(sys.executable).parent}"],
        cwd=installer.parent,
    )
