"""
Spooky's ink: paints Claude's explanation straight onto the user's screen,
each mark appearing alongside the words it illustrates.

One ink, the buddy's own blue, for everything: thin hand-drawn lines, arrows,
rings, boxes, dashed regions with a soft tint, highlights, and small filled
pill labels. Worked examples build up on a small whiteboard alongside the app.

One transparent, click-through, always-on-top canvas covers each monitor that
has something on it. Like the buddy, the canvases are kept out of screenshots,
so the next question sees the screen without old marks. Canvases only repaint
while something moves (a mark being drawn, a fade).

Worked examples stay a little longer for review. A new question wipes the canvas.
"""

import logging
import math
import time

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from spooky.ui.design_system import OVERLAY_CURSOR_BLUE
from spooky.ui.drawing_planner import HIGHLIGHT_LIFETIME_SECONDS, PlannedDrawing, move_planned_drawing
from spooky.ui.hand_drawn_strokes import distance_between, stroke_length
from spooky.ui.pointer_trail import smooth_path_through
from spooky.ui.window_layering import TopLayerKeeper, exclude_from_screen_capture

logger = logging.getLogger(__name__)

FRAME_INTERVAL_MILLISECONDS = 16

# The ink is the buddy's own colour, so the marks read as coming from the pointer.
INK_COLOR = OVERLAY_CURSOR_BLUE
INK_STROKE_WIDTH_IN_PIXELS = 2.4
# A faint dark edge under each stroke keeps it readable on light and dark apps.
INK_EDGE_COLOR = QColor(0, 0, 0, 55)
INK_EDGE_EXTRA_WIDTH_IN_PIXELS = 2.0
REGION_DASH_PATTERN = [4.0, 3.0]
REGION_TINT_ALPHA = 34
HIGHLIGHT_ALPHA = 70
LABEL_TEXT_COLOR = QColor("#FFFFFF")
LABEL_FONT_FAMILY = "Segoe UI"
LABEL_FONT_PIXEL_SIZE = 13
LABEL_HORIZONTAL_PADDING = 8.0
LABEL_VERTICAL_PADDING = 3.0

# The pen waits at the next drawing's start if it begins within this long;
# for longer gaps the buddy goes back to the mouse in between.
PEN_LOOKAHEAD_SECONDS = 2.5

# Once Spooky stops talking (and the last mark is drawn), the marks hold this
# briefly, then fade out over FADE_OUT_SECONDS.
LINGER_AFTER_SPEECH_SECONDS = 0.6
WORK_REVIEW_SECONDS = 8.0
FADE_OUT_SECONDS = 0.4
HIGHLIGHT_FADE_SECONDS = 0.35

# A walkthrough's "click here" ring sits this far outside the control it marks.
TARGET_MARKER_PADDING_IN_PIXELS = 5.0
TARGET_MARKER_CORNER_RADIUS = 9.0
TARGET_MARKER_TINT_ALPHA = 22
POINTER_TRAIL_WIDTH_IN_PIXELS = 3.0


def _ease_out(progress: float) -> float:
    return 1 - (1 - progress) ** 3


class DrawingBoard(QObject):
    """Owns the canvases and the marks on them. Main thread only."""

    # Emitted when the last drawing is gone (faded out or wiped).
    became_empty = Signal()

    def __init__(self, top_layer_keeper: TopLayerKeeper | None = None, is_speech_playing=None) -> None:
        super().__init__()
        # Keeps the canvases above the taskbar, just under the buddy.
        self.top_layer_keeper = top_layer_keeper
        # Asked every frame: marks stay up while this says Spooky is still talking.
        self.is_speech_playing = is_speech_playing or (lambda: False)
        self.planned_drawings: list[PlannedDrawing] = []
        self.canvas_windows_by_screen: dict[tuple[int, int, int, int], DrawingCanvasWindow] = {}
        self.quiet_since_time: float | None = None
        self.fade_out_start_time: float | None = None
        # A walkthrough's "click here" ring (left, top, right, bottom, logical). Unlike
        # the marks, it stays after Spooky stops talking, until the user clicks.
        self.target_marker_box: tuple[float, float, float, float] | None = None
        self.target_marker_screen_geometry: QRect | None = None
        # What the user is drawing with the cursor while they talk (global logical points).
        self.pointer_trail_points: list[tuple[float, float]] = []
        self.pointer_trail_screen_geometries: set[QRect] = set()
        self.frame_timer = QTimer(self)
        self.frame_timer.setInterval(FRAME_INTERVAL_MILLISECONDS)
        self.frame_timer.timeout.connect(self._advance_frame)

    # MARK: Public API

    def play(self, planned_drawings: list[PlannedDrawing]) -> None:
        """Adds drawings; they stay while Spooky talks and clear once it stops."""
        if not planned_drawings:
            return
        self.planned_drawings.extend(planned_drawings)
        self.quiet_since_time = None
        self.fade_out_start_time = None
        for planned_drawing in planned_drawings:
            self._canvas_for(planned_drawing.screen_geometry).show_canvas()
        self.frame_timer.start()
        logger.info(
            "Drawing %d mark(s) over %.1f s",
            len(planned_drawings),
            max(drawing.end_time for drawing in planned_drawings) - min(drawing.start_time for drawing in planned_drawings),
        )

    def clear_now(self) -> None:
        """Wipes everything, a walkthrough's target ring and the user's trail included."""
        self.target_marker_box = None
        self.target_marker_screen_geometry = None
        self.pointer_trail_points = []
        self.pointer_trail_screen_geometries = set()
        self._clear_drawings()

    def set_pointer_trail(self, trail_points: list[tuple[float, float]], screen_geometries: set[QRect]) -> None:
        self.pointer_trail_points = trail_points
        self.pointer_trail_screen_geometries = screen_geometries
        for screen_geometry in screen_geometries:
            self._canvas_for(screen_geometry).show_canvas()
        self._repaint_visible_canvases()

    def clear_pointer_trail(self) -> None:
        if not self.pointer_trail_points:
            return
        self.pointer_trail_points = []
        self.pointer_trail_screen_geometries = set()
        self._hide_unused_canvases()
        self._repaint_visible_canvases()

    def show_target_marker(self, box: tuple[float, float, float, float], screen_geometry: QRect) -> None:
        """Rings the control a walkthrough step asks the user to click, until clear_target_marker."""
        self.target_marker_box = box
        self.target_marker_screen_geometry = QRect(screen_geometry)
        self._hide_unused_canvases()
        self._canvas_for(screen_geometry).show_canvas()
        self._repaint_visible_canvases()

    def clear_target_marker(self) -> None:
        if self.target_marker_box is None:
            return
        self.target_marker_box = None
        self.target_marker_screen_geometry = None
        self._hide_unused_canvases()
        self._repaint_visible_canvases()

    def _clear_drawings(self) -> None:
        had_drawings = bool(self.planned_drawings)
        self.planned_drawings = []
        self.quiet_since_time = None
        self.fade_out_start_time = None
        self.frame_timer.stop()
        self._hide_unused_canvases()
        self._repaint_visible_canvases()
        if had_drawings:
            self.became_empty.emit()

    def _hide_unused_canvases(self) -> None:
        screens_in_use = {self.target_marker_screen_geometry} if self.target_marker_screen_geometry is not None else set()
        screens_in_use.update(drawing.screen_geometry for drawing in self.planned_drawings)
        screens_in_use.update(self.pointer_trail_screen_geometries)
        for canvas_window in self.canvas_windows_by_screen.values():
            if canvas_window.screen_geometry not in screens_in_use:
                canvas_window.hide()

    def _repaint_visible_canvases(self) -> None:
        for canvas_window in self.canvas_windows_by_screen.values():
            if canvas_window.isVisible():
                canvas_window.update()

    @property
    def has_drawings(self) -> bool:
        return bool(self.planned_drawings)

    def move_drawings(self, moved_x: float, moved_y: float) -> None:
        """Shifts the marks, so they stay on their content when the page scrolls or the window is dragged."""
        for planned_drawing in self.planned_drawings:
            move_planned_drawing(planned_drawing, moved_x, moved_y)
        if self.target_marker_box is not None:
            left, top, right, bottom = self.target_marker_box
            self.target_marker_box = (left + moved_x, top + moved_y, right + moved_x, bottom + moved_y)
        self._repaint_visible_canvases()

    def pen_position(self, current_time: float) -> QPointF | None:
        """
        Where the pen is, in global logical pixels: on the tip of what is being
        drawn, or already waiting where the next mark starts if that is only a
        moment away. None when there is nothing to draw for a while.
        """
        penned_drawings = [
            planned_drawing
            for planned_drawing in self.planned_drawings
            if planned_drawing.kind in ("strokes", "region", "highlight", "label")
            and planned_drawing.end_time > current_time
            and planned_drawing.start_time <= current_time + PEN_LOOKAHEAD_SECONDS
        ]
        if not penned_drawings:
            return None
        drawings_in_progress = [drawing for drawing in penned_drawings if drawing.start_time <= current_time]
        if drawings_in_progress:
            planned_drawing = max(drawings_in_progress, key=lambda drawing: drawing.start_time)
            progress = planned_drawing.progress_at(current_time)
        else:
            planned_drawing = min(penned_drawings, key=lambda drawing: drawing.start_time)
            progress = 0.0
        if planned_drawing.kind in ("strokes", "region"):
            return _point_along_strokes(planned_drawing.strokes, progress)
        if planned_drawing.kind == "highlight":
            left, top, right, bottom = planned_drawing.box
            return QPointF(left + (right - left) * progress, (top + bottom) / 2)
        return QPointF(*planned_drawing.text_anchor)

    @property
    def board_opacity(self) -> float:
        if self.fade_out_start_time is None:
            return 1.0
        return max(0.0, min(1.0, 1.0 - (time.monotonic() - self.fade_out_start_time) / FADE_OUT_SECONDS))

    def drawings_visible_on(self, screen_geometry: QRect, current_time: float) -> list[PlannedDrawing]:
        """Marks that have started on this screen, haven't expired, and weren't wiped by a later "clear"."""
        latest_clear_time = max(
            (
                planned_drawing.start_time
                for planned_drawing in self.planned_drawings
                if planned_drawing.kind == "clear" and planned_drawing.start_time <= current_time
            ),
            default=-math.inf,
        )
        return [
            planned_drawing
            for planned_drawing in self.planned_drawings
            if planned_drawing.kind != "clear"
            and planned_drawing.screen_geometry == screen_geometry
            and latest_clear_time < planned_drawing.start_time <= current_time
            and not _has_expired(planned_drawing, current_time)
        ]

    # MARK: Frames

    def _canvas_for(self, screen_geometry: QRect) -> "DrawingCanvasWindow":
        screen_key = (screen_geometry.x(), screen_geometry.y(), screen_geometry.width(), screen_geometry.height())
        if screen_key not in self.canvas_windows_by_screen:
            canvas_window = DrawingCanvasWindow(QRect(screen_geometry), self)
            self.canvas_windows_by_screen[screen_key] = canvas_window
            if self.top_layer_keeper is not None:
                self.top_layer_keeper.keep_below_the_others(canvas_window)
        return self.canvas_windows_by_screen[screen_key]

    def _advance_frame(self) -> None:
        current_time = time.monotonic()
        if not self.planned_drawings:
            self._clear_drawings()
            return

        if self.fade_out_start_time is None:
            last_mark_drawn = all(drawing.end_time <= current_time for drawing in self.planned_drawings)
            if last_mark_drawn and not self.is_speech_playing():
                # Spooky has finished talking and drawing: hold a moment, then fade.
                if self.quiet_since_time is None:
                    self.quiet_since_time = current_time
                has_work = any(drawing.kind == "work" for drawing in self.planned_drawings)
                review_seconds = WORK_REVIEW_SECONDS if has_work else LINGER_AFTER_SPEECH_SECONDS
                if current_time - self.quiet_since_time >= review_seconds:
                    self.fade_out_start_time = current_time
            else:
                self.quiet_since_time = None
        elif current_time >= self.fade_out_start_time + FADE_OUT_SECONDS:
            self._clear_drawings()
            return

        # A static lesson needs no frame-by-frame repaint during review.
        if self.quiet_since_time is not None and self.fade_out_start_time is None:
            if current_time - self.quiet_since_time > HIGHLIGHT_LIFETIME_SECONDS + HIGHLIGHT_FADE_SECONDS:
                return
        for canvas_window in self.canvas_windows_by_screen.values():
            if canvas_window.isVisible():
                canvas_window.update()


def _has_expired(planned_drawing: PlannedDrawing, current_time: float) -> bool:
    if planned_drawing.lifetime_seconds is None:
        return False
    return current_time > planned_drawing.end_time + planned_drawing.lifetime_seconds + HIGHLIGHT_FADE_SECONDS


def _point_along_strokes(strokes, progress: float) -> QPointF | None:
    remaining_length = progress * sum(stroke_length(stroke) for stroke in strokes)
    last_point = None
    for stroke in strokes:
        for previous_point, next_point in zip(stroke, stroke[1:]):
            segment_length = distance_between(previous_point, next_point)
            if remaining_length <= segment_length and segment_length > 0:
                fraction = remaining_length / segment_length
                return QPointF(
                    previous_point[0] + (next_point[0] - previous_point[0]) * fraction,
                    previous_point[1] + (next_point[1] - previous_point[1]) * fraction,
                )
            remaining_length -= segment_length
            last_point = next_point
    return QPointF(*last_point) if last_point is not None else None


def _visible_paths(strokes, progress: float) -> list[QPainterPath]:
    """The strokes as far as the pen has got: earlier ones whole, the current one partly."""
    remaining_length = progress * sum(stroke_length(stroke) for stroke in strokes)
    visible_paths: list[QPainterPath] = []
    for stroke in strokes:
        if remaining_length <= 0 or len(stroke) < 2:
            break
        stroke_path = QPainterPath(QPointF(*stroke[0]))
        for previous_point, next_point in zip(stroke, stroke[1:]):
            segment_length = distance_between(previous_point, next_point)
            if remaining_length >= segment_length:
                stroke_path.lineTo(QPointF(*next_point))
                remaining_length -= segment_length
                continue
            fraction = remaining_length / segment_length if segment_length else 1.0
            stroke_path.lineTo(
                QPointF(
                    previous_point[0] + (next_point[0] - previous_point[0]) * fraction,
                    previous_point[1] + (next_point[1] - previous_point[1]) * fraction,
                )
            )
            remaining_length = 0
            break
        visible_paths.append(stroke_path)
    return visible_paths


def _rounded_pen(color: QColor, width: float) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


class DrawingCanvasWindow(QWidget):
    """A transparent, click-through sheet over one monitor that paints the marks for that monitor."""

    def __init__(self, screen_geometry: QRect, drawing_board: DrawingBoard) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.screen_geometry = screen_geometry
        self.drawing_board = drawing_board
        self.has_applied_capture_exclusion = False
        self.setGeometry(screen_geometry)

    def show_canvas(self) -> None:
        if not self.isVisible():
            self.setGeometry(self.screen_geometry)
            self.show()
        if not self.has_applied_capture_exclusion:
            self.has_applied_capture_exclusion = exclude_from_screen_capture(self)
            if not self.has_applied_capture_exclusion:
                logger.warning("SetWindowDisplayAffinity failed; drawings may appear in screenshots")

    # MARK: Painting

    def paintEvent(self, paint_event) -> None:
        current_time = time.monotonic()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Marks are in global logical coordinates; this window starts at the screen's corner.
        painter.translate(-self.screen_geometry.x(), -self.screen_geometry.y())
        if self.drawing_board.target_marker_screen_geometry == self.screen_geometry:
            # Painted at full strength: it doesn't fade with the marks when Spooky stops talking.
            self._paint_target_marker(painter, self.drawing_board.target_marker_box)
        if self.screen_geometry in self.drawing_board.pointer_trail_screen_geometries:
            self._paint_pointer_trail(painter)
        painter.setOpacity(self.drawing_board.board_opacity)
        visible_drawings = self.drawing_board.drawings_visible_on(self.screen_geometry, current_time)
        # Highlighter and region tints go under the ink; labels sit on top of everything.
        layer_order = {"highlight": 0, "region": 1, "strokes": 2, "label": 3, "work": 4}
        visible_drawings.sort(key=lambda drawing: (layer_order[drawing.kind], drawing.start_time))
        for planned_drawing in visible_drawings:
            progress = planned_drawing.progress_at(current_time)
            if planned_drawing.kind == "strokes":
                self._paint_strokes(painter, planned_drawing, progress)
            elif planned_drawing.kind == "region":
                self._paint_region(painter, planned_drawing, progress)
            elif planned_drawing.kind == "highlight":
                self._paint_highlight(painter, planned_drawing, progress, current_time)
            elif planned_drawing.kind == "label":
                self._paint_label(painter, planned_drawing, progress)
        work_lines = [drawing for drawing in visible_drawings if drawing.kind == "work"]
        if work_lines:
            self._paint_work(painter, work_lines)
        painter.end()

    def _paint_work(self, painter: QPainter, work_lines: list[PlannedDrawing]) -> None:
        """Keep the latest working legible, even over a busy page or on a second monitor."""
        screen = self.screen_geometry
        width = min(460, max(260, round(screen.width() * 0.36)), screen.width() - 40)
        if width < 120:
            return
        left = screen.left() + 20 if work_lines[0].board_side == "left" else screen.right() - width - 19
        top = screen.top() + 56
        text_width = width - 66
        font = QFont(LABEL_FONT_FAMILY)
        font.setPixelSize(20)
        font.setWeight(QFont.Weight.Medium)
        metrics = QFontMetricsF(font)
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWrapAnywhere
        # Measure whole expressions. Eliding the final digits changes the maths.
        rows = []
        height = 16
        for index in range(len(work_lines) - 1, max(-1, len(work_lines) - 7), -1):
            text = work_lines[index].text
            bounds = metrics.boundingRect(QRectF(0, 0, text_width, 1000), int(flags), text)
            row_height = max(46, math.ceil(bounds.height()) + 16)
            if height + row_height > screen.height() - 148:
                break
            rows.append((index + 1, text, row_height))
            height += row_height
        if not rows:
            return
        painter.save()
        painter.setBrush(QColor("#FCFDFF"))
        painter.setPen(QPen(QColor("#A4BDE5"), 1.5))
        painter.drawRoundedRect(QRectF(left, top, width, height), 15, 15)
        number_font = QFont(LABEL_FONT_FAMILY)
        number_font.setPixelSize(13)
        number_font.setWeight(QFont.Weight.Bold)
        row_top = top + 8
        for number, text, row_height in reversed(rows):
            is_latest = number == len(work_lines)
            painter.setPen(Qt.PenStyle.NoPen)
            if is_latest:
                painter.setBrush(QColor("#EAF2FF"))
                painter.drawRoundedRect(QRectF(left + 8, row_top, width - 16, row_height), 9, 9)
            badge = QRectF(left + 16, row_top + (row_height - 24) / 2, 24, 24)
            painter.setBrush(QColor("#1959BD") if is_latest else QColor("#E4ECF8"))
            painter.drawEllipse(badge)
            painter.setFont(number_font)
            painter.setPen(QColor("#FFFFFF") if is_latest else QColor("#35557E"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(number))
            painter.setFont(font)
            painter.setPen(QColor("#143D85") if is_latest else QColor("#1A2B45"))
            painter.drawText(QRectF(left + 50, row_top, text_width, row_height), int(flags), text)
            row_top += row_height
        painter.restore()

    def _paint_pointer_trail(self, painter: QPainter) -> None:
        trail_path = smooth_path_through(self.drawing_board.pointer_trail_points)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(_rounded_pen(INK_EDGE_COLOR, POINTER_TRAIL_WIDTH_IN_PIXELS + INK_EDGE_EXTRA_WIDTH_IN_PIXELS))
        painter.drawPath(trail_path)
        painter.setPen(_rounded_pen(INK_COLOR, POINTER_TRAIL_WIDTH_IN_PIXELS))
        painter.drawPath(trail_path)

    def _paint_target_marker(self, painter: QPainter, box: tuple[float, float, float, float]) -> None:
        left, top, right, bottom = box
        padding = TARGET_MARKER_PADDING_IN_PIXELS
        marker_area = QRectF(left - padding, top - padding, right - left + 2 * padding, bottom - top + 2 * padding)
        tint_color = QColor(INK_COLOR)
        tint_color.setAlpha(TARGET_MARKER_TINT_ALPHA)
        painter.save()
        painter.setBrush(tint_color)
        painter.setPen(_rounded_pen(INK_EDGE_COLOR, INK_STROKE_WIDTH_IN_PIXELS + INK_EDGE_EXTRA_WIDTH_IN_PIXELS))
        painter.drawRoundedRect(marker_area, TARGET_MARKER_CORNER_RADIUS, TARGET_MARKER_CORNER_RADIUS)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(_rounded_pen(INK_COLOR, INK_STROKE_WIDTH_IN_PIXELS))
        painter.drawRoundedRect(marker_area, TARGET_MARKER_CORNER_RADIUS, TARGET_MARKER_CORNER_RADIUS)
        painter.restore()

    def _paint_strokes(self, painter: QPainter, planned_drawing: PlannedDrawing, progress: float) -> None:
        visible_paths = _visible_paths(planned_drawing.strokes, progress)
        # Edge first, then ink, over all strokes, so where strokes cross the edge never cuts the ink.
        for pen in (
            _rounded_pen(INK_EDGE_COLOR, INK_STROKE_WIDTH_IN_PIXELS + INK_EDGE_EXTRA_WIDTH_IN_PIXELS),
            _rounded_pen(INK_COLOR, INK_STROKE_WIDTH_IN_PIXELS),
        ):
            for stroke_path in visible_paths:
                painter.strokePath(stroke_path, pen)

    def _paint_region(self, painter: QPainter, planned_drawing: PlannedDrawing, progress: float) -> None:
        left, top, right, bottom = planned_drawing.box
        # The tint fills in as the dashed outline is traced around it.
        tint_color = QColor(INK_COLOR)
        tint_color.setAlpha(round(REGION_TINT_ALPHA * _ease_out(progress)))
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tint_color)
        painter.drawRoundedRect(QRectF(left, top, right - left, bottom - top), 8, 8)
        dashed_pen = QPen(INK_COLOR, INK_STROKE_WIDTH_IN_PIXELS - 0.6)
        dashed_pen.setDashPattern(REGION_DASH_PATTERN)
        dashed_pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        for stroke_path in _visible_paths(planned_drawing.strokes, progress):
            painter.strokePath(stroke_path, dashed_pen)
        painter.restore()

    def _paint_highlight(
        self, painter: QPainter, planned_drawing: PlannedDrawing, progress: float, current_time: float
    ) -> None:
        left, top, right, bottom = planned_drawing.box
        # Swiped on left to right like a highlighter, then fades by itself after its lifetime.
        fade_start_time = planned_drawing.end_time + planned_drawing.lifetime_seconds
        fade_progress = max(0.0, min(1.0, (current_time - fade_start_time) / HIGHLIGHT_FADE_SECONDS))
        highlight_color = QColor(INK_COLOR)
        highlight_color.setAlpha(round(HIGHLIGHT_ALPHA * (1.0 - fade_progress)))
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(highlight_color)
        painter.drawRoundedRect(QRectF(left, top, (right - left) * progress, bottom - top), 4, 4)
        painter.restore()

    def _paint_label(self, painter: QPainter, planned_drawing: PlannedDrawing, progress: float) -> None:
        label_font = QFont(LABEL_FONT_FAMILY)
        label_font.setPixelSize(LABEL_FONT_PIXEL_SIZE)
        label_font.setWeight(QFont.Weight.DemiBold)
        font_metrics = QFontMetricsF(label_font)
        pill_width = font_metrics.horizontalAdvance(planned_drawing.text) + 2 * LABEL_HORIZONTAL_PADDING
        pill_height = font_metrics.height() + 2 * LABEL_VERTICAL_PADDING
        center_x, center_y = planned_drawing.text_anchor
        # Kept fully on its screen even if the anchor is near an edge.
        center_x = max(self.screen_geometry.left() + pill_width / 2 + 2, min(center_x, self.screen_geometry.right() - pill_width / 2 - 2))
        center_y = max(self.screen_geometry.top() + pill_height / 2 + 2, min(center_y, self.screen_geometry.bottom() - pill_height / 2 - 2))
        pill_area = QRectF(center_x - pill_width / 2, center_y - pill_height / 2, pill_width, pill_height)

        painter.save()
        # Pops in from a little smaller, like a sticker.
        scale = 0.7 + 0.3 * _ease_out(progress)
        painter.translate(pill_area.center())
        painter.scale(scale, scale)
        painter.translate(-pill_area.center())
        painter.setOpacity(painter.opacity() * min(1.0, progress * 2.5))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 45))
        painter.drawRoundedRect(pill_area.translated(0, 1.5), pill_height / 2, pill_height / 2)
        painter.setBrush(INK_COLOR)
        painter.drawRoundedRect(pill_area, pill_height / 2, pill_height / 2)
        painter.setFont(label_font)
        painter.setPen(LABEL_TEXT_COLOR)
        painter.drawText(pill_area, Qt.AlignmentFlag.AlignCenter, planned_drawing.text)
        painter.restore()
