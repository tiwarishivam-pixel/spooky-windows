"""
Multi-monitor screenshots for the companion. Port of CompanionScreenCaptureUtility.swift.

Uses Qt's QScreen.grabWindow, so it must run on the main thread (call it
through MainThreadInvoker.run_and_wait from background threads). Spooky's own
overlay is kept out of the screenshot with SetWindowDisplayAffinity in
buddy_overlay_window.py, the Windows equivalent of ScreenCaptureKit's
excludingWindows filter.
"""

from dataclasses import dataclass

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRect, Qt
from PySide6.QtGui import QCursor, QGuiApplication, QImage

from spooky.ui.design_system import OVERLAY_CURSOR_BLUE
from spooky.ui.pointer_trail import bounding_box, paint_trail_on_screenshot, trail_points_in_screenshot_pixels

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
    # The capture at the screen's real resolution, kept for zoomed-in crops when
    # pointing needs a closer look. QImage (unlike QPixmap) is safe off the main thread.
    full_resolution_image: QImage
    # Physical pixels per logical pixel on this screen (1.5 at 150% scaling).
    device_pixel_ratio: float
    # Where the user drew with the cursor while asking (left, top, right, bottom in
    # screenshot pixels), if they did on this screen. The line is painted on the JPEG.
    pointer_trail_box: tuple[int, int, int, int] | None = None

    def logical_to_physical(self, logical_point: QPointF) -> tuple[float, float]:
        """
        Qt logical global coordinates -> Windows physical global coordinates.
        Qt keeps each screen's top-left corner the same in both systems and scales
        only the distance from it, so this stays right on mixed-DPI setups.
        """
        screen_origin = self.screen_geometry.topLeft()
        return (
            screen_origin.x() + (logical_point.x() - screen_origin.x()) * self.device_pixel_ratio,
            screen_origin.y() + (logical_point.y() - screen_origin.y()) * self.device_pixel_ratio,
        )

    def physical_to_logical(self, physical_x: float, physical_y: float) -> QPointF:
        screen_origin = self.screen_geometry.topLeft()
        return QPointF(
            screen_origin.x() + (physical_x - screen_origin.x()) / self.device_pixel_ratio,
            screen_origin.y() + (physical_y - screen_origin.y()) / self.device_pixel_ratio,
        )


class ScreenCaptureError(Exception):
    pass


def capture_all_screens_as_jpeg(pointer_trail_points: list[tuple[float, float]] | None = None) -> list[ScreenCapture]:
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

        # Only on this copy: zoomed pointing checks read the full-resolution one and need it clean.
        pointer_trail_box = None
        screenshot_trail_points = trail_points_in_screenshot_pixels(
            pointer_trail_points or [], screen_geometry, downsized_image.width(), downsized_image.height()
        )
        if len(screenshot_trail_points) >= 2:
            paint_trail_on_screenshot(downsized_image, screenshot_trail_points, OVERLAY_CURSOR_BLUE)
            pointer_trail_box = bounding_box(screenshot_trail_points)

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
                full_resolution_image=full_resolution_image,
                # Measured from the capture itself rather than screen.devicePixelRatio(),
                # so the crop math always matches the pixels we actually have.
                device_pixel_ratio=full_resolution_image.width() / screen_geometry.width(),
                pointer_trail_box=pointer_trail_box,
            )
        )

    if not captured_screens:
        raise ScreenCaptureError("Failed to capture any screen")

    return captured_screens
