"""
"Circle and ask" (HeyClicky's spatial context): while the user talks, moving the
mouse leaves a trail of paint, so they can circle or underline the thing they
mean. The trail is painted on the drawing board for them, and into the
screenshot for Claude (Spooky's canvases are hidden from screenshots, so it
wouldn't get there otherwise).

A hand resting on the mouse jiggles it, so nothing shows until the cursor has
really travelled.
"""

import math

from PySide6.QtCore import QObject, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QImage, QPainter, QPainterPath, QPen

SAMPLE_INTERVAL_MILLISECONDS = 16
# Closer samples add nothing and make the path heavier.
SMALLEST_STEP_IN_PIXELS = 2.0
# Less travel than this is a resting hand, not a mark.
SMALLEST_TRAIL_LENGTH_IN_PIXELS = 40.0
SCREENSHOT_TRAIL_WIDTH_IN_PIXELS = 3.0


class PointerTrailPath:
    """The points of one trail in Qt global logical coordinates. Plain geometry, so it can be tested."""

    def __init__(self) -> None:
        self.points: list[tuple[float, float]] = []
        self.length = 0.0

    def add_point(self, x: float, y: float) -> bool:
        """Returns True if the point was far enough from the last one to count."""
        if self.points:
            last_x, last_y = self.points[-1]
            step_length = math.hypot(x - last_x, y - last_y)
            if step_length < SMALLEST_STEP_IN_PIXELS:
                return False
            self.length += step_length
        self.points.append((x, y))
        return True

    @property
    def is_meaningful(self) -> bool:
        return self.length >= SMALLEST_TRAIL_LENGTH_IN_PIXELS


def trail_points_in_screenshot_pixels(
    trail_points: list[tuple[float, float]],
    screen_geometry: QRect,
    screenshot_width_in_pixels: int,
    screenshot_height_in_pixels: int,
) -> list[tuple[float, float]]:
    """The part of the trail on this screen, as pixel positions in its screenshot."""
    horizontal_scale = screenshot_width_in_pixels / screen_geometry.width()
    vertical_scale = screenshot_height_in_pixels / screen_geometry.height()
    return [
        ((x - screen_geometry.x()) * horizontal_scale, (y - screen_geometry.y()) * vertical_scale)
        for x, y in trail_points
        if screen_geometry.contains(int(x), int(y))
    ]


def bounding_box(points: list[tuple[float, float]]) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) in whole pixels."""
    return (
        int(min(x for x, _ in points)),
        int(min(y for _, y in points)),
        int(max(x for x, _ in points)),
        int(max(y for _, y in points)),
    )


def smooth_path_through(points: list[tuple[float, float]]) -> QPainterPath:
    """Curves through the midpoints, so samples of a quick circle don't show as corners."""
    painter_path = QPainterPath()
    if not points:
        return painter_path
    painter_path.moveTo(*points[0])
    for point_index in range(1, len(points) - 1):
        control_x, control_y = points[point_index]
        next_x, next_y = points[point_index + 1]
        painter_path.quadTo(control_x, control_y, (control_x + next_x) / 2, (control_y + next_y) / 2)
    painter_path.lineTo(*points[-1])
    return painter_path


def paint_trail_on_screenshot(image: QImage, screenshot_points: list[tuple[float, float]], ink_color: QColor) -> None:
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(ink_color, SCREENSHOT_TRAIL_WIDTH_IN_PIXELS)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.drawPath(smooth_path_through(screenshot_points))
    painter.end()


class PointerTrailRecorder(QObject):
    """Samples the cursor while the user talks and keeps the drawing board's trail up to date. Main thread only."""

    def __init__(self, drawing_board) -> None:
        super().__init__()
        self.drawing_board = drawing_board
        self.trail_path = PointerTrailPath()
        self.screen_geometries: set[QRect] = set()
        self.sample_timer = QTimer(self)
        self.sample_timer.setInterval(SAMPLE_INTERVAL_MILLISECONDS)
        self.sample_timer.timeout.connect(self._sample_cursor)

    def start(self) -> None:
        self.clear()
        self.sample_timer.start()

    def stop(self) -> None:
        """Stops recording; the trail stays up until it has gone into the screenshot and the answer starts."""
        self.sample_timer.stop()

    def clear(self) -> None:
        self.sample_timer.stop()
        self.trail_path = PointerTrailPath()
        self.screen_geometries = set()
        self.drawing_board.clear_pointer_trail()

    @property
    def trail_points(self) -> list[tuple[float, float]]:
        """What the user drew, or nothing if they only rested a hand on the mouse."""
        return list(self.trail_path.points) if self.trail_path.is_meaningful else []

    def _sample_cursor(self) -> None:
        cursor_position = QCursor.pos()
        if not self.trail_path.add_point(cursor_position.x(), cursor_position.y()):
            return
        cursor_screen = QGuiApplication.screenAt(cursor_position)
        if cursor_screen is not None:
            self.screen_geometries.add(cursor_screen.geometry())
        if self.trail_path.is_meaningful:
            self.drawing_board.set_pointer_trail(self.trail_path.points, set(self.screen_geometries))

