"""Fetch public diagrams only for explicit online lesson requests."""

import json
import threading
import time
from dataclasses import dataclass

import httpx
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QImageReader, QPainter

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
THUMBNAIL_HOSTS = frozenset({"upload.wikimedia.org", "thumb.wikimedia.org"})
REQUEST_TIMEOUT = 8.0
LOOKUP_BUDGET = 16.0


@dataclass(frozen=True)
class DiagramReference:
    file_name: str
    license_name: str
    jpeg: bytes


def _read(client, url, limit, deadline, cancellation_event, params=None):
    remaining = deadline - time.monotonic()
    if cancellation_event.is_set() or remaining <= 0:
        return None
    with client.stream("GET", url, params=params, timeout=min(REQUEST_TIMEOUT, remaining)) as response:
        if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
            return None
        data = bytearray()
        for block in response.iter_bytes():
            if cancellation_event.is_set() or time.monotonic() >= deadline or len(data) + len(block) > limit:
                return None
            data.extend(block)
        return bytes(data)


def _raster_thumbnail(data: bytes) -> bytes | None:
    # Use a bounded in-memory raster. Never open HTML, SVG or a remote URL in a widget.
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        image_format = b"png"
    elif data.startswith(b"\xff\xd8\xff"):
        image_format = b"jpeg"
    else:
        return None
    source = QBuffer()
    source.setData(data)
    source.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(source, image_format)
    reader.setAutoDetectImageFormat(False)
    size = reader.size()
    if size.isEmpty() or max(size.width(), size.height()) > 1800:
        return None
    image = reader.read()
    if image.isNull():
        return None
    if image.hasAlphaChannel():
        paper = QImage(image.size(), QImage.Format.Format_RGB32)
        paper.fill(0xFFFFFFFF)
        painter = QPainter(paper)
        painter.drawImage(0, 0, image)
        painter.end()
        image = paper
    output = QBuffer()
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    return bytes(output.data()) if image.save(output, "JPEG", 90) else None


def fetch_diagram(public_topic: str, cancellation_event: threading.Event) -> DiagramReference | None:
    """Read one public-domain Commons thumbnail. A failed lookup leaves the sketch path available."""
    params = {
        "action": "query", "format": "json", "formatversion": 2, "generator": "search",
        "gsrsearch": public_topic + " diagram", "gsrnamespace": 6, "gsrlimit": 8,
        "prop": "imageinfo", "iiprop": "url|extmetadata",
        "iiurlwidth": 800, "iiextmetadatafilter": "LicenseShortName",
    }
    headers = {"User-Agent": "SpookyWindows/1.2 (+https://getspooky.vercel.app/)", "Accept-Encoding": "identity"}
    deadline = time.monotonic() + LOOKUP_BUDGET
    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT, follow_redirects=False, headers=headers) as client:
            payload = _read(client, COMMONS_API, 96_000, deadline, cancellation_event, params)
            if not payload:
                return None
            pages = json.loads(payload)["query"]["pages"]
            for page in sorted(pages, key=lambda page: page.get("index", 100)):
                if not page.get("imageinfo"):
                    continue
                info = page["imageinfo"][0]
                license_name = info.get("extmetadata", {}).get("LicenseShortName", {}).get("value")
                if license_name not in ("Public domain", "CC0", "CC0 1.0"):
                    continue
                if cancellation_event.is_set() or time.monotonic() >= deadline:
                    return None
                try:
                    url = httpx.URL(info.get("thumburl", ""))
                except (httpx.InvalidURL, TypeError):
                    continue
                if (url.scheme != "https" or url.host not in THUMBNAIL_HOSTS or url.port
                        or url.userinfo or not url.path.startswith("/wikipedia/commons/")):
                    continue
                try:
                    data = _read(client, url, 1_500_000, deadline, cancellation_event)
                except httpx.HTTPError:
                    # A failed thumbnail should not hide the other licensed results.
                    continue
                jpeg = _raster_thumbnail(data) if data else None
                if jpeg and not cancellation_event.is_set():
                    return DiagramReference(str(page["title"])[:180], license_name, jpeg)
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
    return None
