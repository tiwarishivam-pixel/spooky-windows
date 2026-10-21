"""
Multi-monitor screenshots for the companion. Port of CompanionScreenCaptureUtility.swift.

Uses Qt's QScreen.grabWindow, so it must run on the main thread (call it
through MainThreadInvoker.run_and_wait from background threads). Spooky's own
overlay is kept out of the screenshot with SetWindowDisplayAffinity in
buddy_overlay_window.py, the Windows equivalent of ScreenCaptureKit's
excludingWindows filter.
"""

from dataclasses import dataclass

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRect, Qt
from PySide6.QtGui import QCursor, QGuiApplication

# Longest edge of the screenshot we send to Claude. Same as the macOS version.
SCREENSHOT_MAX_DIMENSION_IN_PIXELS = 1280
SCREENSHOT_JPEG_QUALITY = 80


@dataclass(frozen=True)
class ScreenCapture:
    jpeg_image_bytes: bytes
    label: str
    is_cursor_screen: bool
    # Qt logical (DPI-independent) geometry of the screen in global desktop coordinates.
    screen_geometry: QRect
    screenshot_width_in_pixels: int
    screenshot_height_in_pixels: int


class ScreenCaptureError(Exception):
    pass


def capture_all_screens_as_jpeg() -> list[ScreenCapture]:
    all_screens = QGuiApplication.screens()
    if not all_screens:
        raise ScreenCaptureError("No display available for capture")

    cursor_position = QCursor.pos()

    # Cursor screen first, so "screen 1" is always where the user is looking.
    sorted_screens = sorted(
        all_screens,
        key=lambda screen: 0 if screen.geometry().contains(cursor_position) else 1,
    )

    captured_screens: list[ScreenCapture] = []
    for screen_index, screen in enumerate(sorted_screens):
        screen_geometry = screen.geometry()
        is_cursor_screen = screen_geometry.contains(cursor_position)

        full_resolution_image = screen.grabWindow(0).toImage()
        if full_resolution_image.isNull():
            continue

        downsized_image = full_resolution_image.scaled(
            SCREENSHOT_MAX_DIMENSION_IN_PIXELS,
            SCREENSHOT_MAX_DIMENSION_IN_PIXELS,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

        jpeg_byte_array = QByteArray()
        jpeg_buffer = QBuffer(jpeg_byte_array)
        jpeg_buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        downsized_image.save(jpeg_buffer, "JPEG", SCREENSHOT_JPEG_QUALITY)
        jpeg_buffer.close()

        if len(sorted_screens) == 1:
            screen_label = "user's screen (cursor is here)"
        elif is_cursor_screen:
            screen_label = (
                f"screen {screen_index + 1} of {len(sorted_screens)} — cursor is on this screen (primary focus)"
            )
        else:
            screen_label = f"screen {screen_index + 1} of {len(sorted_screens)} — secondary screen"

        captured_screens.append(
            ScreenCapture(
                jpeg_image_bytes=bytes(jpeg_byte_array.data()),
                label=screen_label,
                is_cursor_screen=is_cursor_screen,
                screen_geometry=QRect(screen_geometry),
                screenshot_width_in_pixels=downsized_image.width(),
                screenshot_height_in_pixels=downsized_image.height(),
            )
        )

    if not captured_screens:
        raise ScreenCaptureError("Failed to capture any screen")

    return captured_screens
