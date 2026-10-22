"""
Spooky's whiteboard: draws Claude's explanation over the screen, stroke by
stroke, each one starting when the words it belongs to are spoken.

One transparent, click-through, always-on-top canvas covers each monitor that
has something drawn on it. Like the buddy, the canvases are kept out of
screenshots, so the next question sees the screen without old scribbles.
Canvases only repaint while something is being drawn or fading, so a finished
drawing costs nothing.

Drawings stay while Spooky talks and a while after, then fade out. Pressing the
push-to-talk shortcut again wipes them at once.
"""

import ctypes
import logging
import math
import random
import sys
import time
from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from spooky.ai.drawing_script_parser import DrawingCommand
from spooky.ai.point_tag_parser import map_screenshot_point_to_screen_point
from spooky.screen.screen_capture import ScreenCapture
from spooky.ui.window_layering import TopLayerKeeper
from spooky.ui.hand_drawn_strokes import (
    Point,
    Stroke,
    arrowhead_strokes,
    distance_between,
    hand_drawn_box,
    hand_drawn_loop,
    hand_drawn_path,
    stroke_length,
)

logger = logging.getLogger(__name__)

FRAME_INTERVAL_MILLISECONDS = 16

# Bright marker colours that stay readable on light and dark apps alike.
DRAWING_COLORS = {
    "red": QColor("#FF3B30"),
    "blue": QColor("#2F80FF"),
    "green": QColor("#2ECC71"),
    "yellow": QColor("#FFD60A"),
    "orange": QColor("#FF9500"),
    "purple": QColor("#B15CFF"),
    "pink": QColor("#FF2D78"),
    "white": QColor("#FFFFFF"),
    "black": QColor("#151515"),
}
# Dark colours get a light edge, light colours a dark one, so every stroke
# stands out from whatever it is drawn over.
COLORS_WITH_LIGHT_EDGE = {"black", "blue", "purple"}
EDGE_ALPHA = 120
EDGE_EXTRA_WIDTH_IN_PIXELS = 3.0
HIGHLIGHT_ALPHA = 80

STROKE_WIDTHS_IN_PIXELS = {"thin": 2.5, "normal": 4.0, "thick": 6.5}
TEXT_SIZES_IN_PIXELS = {"small": 20, "medium": 28, "large": 40}
# Windows ships these handwriting fonts; the first one installed is used.
HANDWRITING_FONT_FAMILIES = ["Ink Free", "Segoe Print", "Comic Sans MS"]

# How fast the pen moves, and limits so short marks are still visible being
# drawn and long routes don't hold up the next drawing for ages.
PEN_SPEED_IN_PIXELS_PER_SECOND = 1000.0
SHORTEST_STROKE_SECONDS = 0.3
LONGEST_STROKE_SECONDS = 1.4
SECONDS_PER_HANDWRITTEN_CHARACTER = 0.045
HIGHLIGHT_SWIPE_SECONDS = 0.35
# A short pause between drawings, like a pen lifting off the board.
PAUSE_BETWEEN_DRAWINGS_SECONDS = 0.08

# After the last word, drawings stay this long before fading out.
DRAWINGS_LINGER_AFTER_SPEECH_SECONDS = 15.0
FADE_OUT_SECONDS = 0.8

WINDOWS_DISPLAY_AFFINITY_EXCLUDE_FROM_CAPTURE = 0x00000011


@dataclass
class PlannedDrawing:
    """One drawing, mapped onto the real screen and given its moment to appear."""

    kind: str  # "strokes", "highlight", "text" or "clear"
    # Qt logical geometry of the monitor it is drawn on.
    screen_geometry: QRect
    start_time: float
    duration: float
    color_name: str = "red"
    pen_width: float = STROKE_WIDTHS_IN_PIXELS["normal"]
    # Global logical coordinates.
    strokes: list[Stroke] = field(default_factory=list)
    highlight_box: tuple[float, float, float, float] | None = None
    text: str = ""
    text_anchor: Point | None = None
    text_pixel_size: int = TEXT_SIZES_IN_PIXELS["medium"]

    @property
    def end_time(self) -> float:
        return self.start_time + self.duration

    def progress_at(self, current_time: float) -> float:
        if self.duration <= 0:
            return 1.0
        return max(0.0, min(1.0, (current_time - self.start_time) / self.duration))


# MARK: - Planning


def plan_drawings(
    drawing_commands: list[DrawingCommand],
    resolve_screen_capture: Callable[[int | None], ScreenCapture],
    speech_start_time: float,
    seconds_into_speech_for_character: Callable[[int], float],
) -> list[PlannedDrawing]:
    """
    Turns Claude's commands (screenshot pixels, tied to words) into drawings on
    the real screen with start times. Drawings never overlap in time: each
    starts at its words, or right after the previous one if that is still
    being drawn, the way a teacher draws one thing at a time.
    """
    planned_drawings: list[PlannedDrawing] = []
    previous_drawing_end_time = speech_start_time
    for command_index, drawing_command in enumerate(drawing_commands):
        screen_capture = resolve_screen_capture(drawing_command.screen_number)
        words_start_time = speech_start_time + seconds_into_speech_for_character(
            drawing_command.speech_character_offset
        )
        start_time = max(words_start_time, previous_drawing_end_time)
        # Same command, same wobble: seeded so a redraw never shimmers.
        random_generator = random.Random(hash((command_index, drawing_command.shape, drawing_command.points)))
        planned_drawing = _plan_one_drawing(drawing_command, screen_capture, start_time, random_generator)
        if planned_drawing is None:
            continue
        planned_drawings.append(planned_drawing)
        if planned_drawing.kind != "clear":
            previous_drawing_end_time = planned_drawing.end_time + PAUSE_BETWEEN_DRAWINGS_SECONDS
    return planned_drawings


def _map_point(screen_capture: ScreenCapture, screenshot_point: Point) -> Point:
    screen_geometry = screen_capture.screen_geometry
    return map_screenshot_point_to_screen_point(
        screenshot_point,
        screen_capture.screenshot_width_in_pixels,
        screen_capture.screenshot_height_in_pixels,
        screen_geometry.x(),
        screen_geometry.y(),
        screen_geometry.width(),
        screen_geometry.height(),
    )


def _map_box(screen_capture: ScreenCapture, screenshot_box: tuple[float, float, float, float]):
    left, top = _map_point(screen_capture, (screenshot_box[0], screenshot_box[1]))
    right, bottom = _map_point(screen_capture, (screenshot_box[2], screenshot_box[3]))
    return (left, top, right, bottom)


def _stroke_drawing_seconds(strokes: list[Stroke]) -> float:
    total_length = sum(stroke_length(stroke) for stroke in strokes)
    return min(LONGEST_STROKE_SECONDS, max(SHORTEST_STROKE_SECONDS, total_length / PEN_SPEED_IN_PIXELS_PER_SECOND))


def _plan_one_drawing(
    drawing_command: DrawingCommand,
    screen_capture: ScreenCapture,
    start_time: float,
    random_generator: random.Random,
) -> PlannedDrawing | None:
    common_fields = {
        "screen_geometry": QRect(screen_capture.screen_geometry),
        "start_time": start_time,
        "color_name": drawing_command.color,
        "pen_width": STROKE_WIDTHS_IN_PIXELS[drawing_command.stroke_width],
    }
    shape = drawing_command.shape

    if shape == "clear":
        return PlannedDrawing(kind="clear", duration=0.0, **common_fields)

    if shape in ("line", "curve", "arrow"):
        screen_points = [_map_point(screen_capture, point) for point in drawing_command.points]
        # An arrow with several points bends through them; with two it is straight.
        is_curved = shape == "curve" or (shape == "arrow" and len(screen_points) > 2)
        main_stroke = hand_drawn_path(screen_points, is_curved, random_generator)
        strokes = [main_stroke]
        if shape == "arrow" and stroke_length(main_stroke) > 4:
            strokes.extend(arrowhead_strokes(main_stroke, head_length=10.0 + 2.0 * common_fields["pen_width"]))
        return PlannedDrawing(kind="strokes", strokes=strokes, duration=_stroke_drawing_seconds(strokes), **common_fields)

    if shape in ("ellipse", "rect"):
        screen_box = _map_box(screen_capture, drawing_command.box)
        strokes = [hand_drawn_loop(screen_box, random_generator)] if shape == "ellipse" else hand_drawn_box(
            screen_box, random_generator
        )
        return PlannedDrawing(kind="strokes", strokes=strokes, duration=_stroke_drawing_seconds(strokes), **common_fields)

    if shape == "highlight":
        return PlannedDrawing(
            kind="highlight",
            highlight_box=_map_box(screen_capture, drawing_command.box),
            duration=HIGHLIGHT_SWIPE_SECONDS,
            **common_fields,
        )

    if shape == "text":
        return PlannedDrawing(
            kind="text",
            text=drawing_command.text,
            text_anchor=_map_point(screen_capture, drawing_command.anchor),
            text_pixel_size=TEXT_SIZES_IN_PIXELS[drawing_command.text_size],
            duration=max(SHORTEST_STROKE_SECONDS, len(drawing_command.text) * SECONDS_PER_HANDWRITTEN_CHARACTER),
            **common_fields,
        )
    return None


def move_planned_drawing(planned_drawing: PlannedDrawing, moved_x: float, moved_y: float) -> None:
    planned_drawing.strokes = [
        [(point_x + moved_x, point_y + moved_y) for point_x, point_y in stroke] for stroke in planned_drawing.strokes
    ]
    if planned_drawing.highlight_box is not None:
        left, top, right, bottom = planned_drawing.highlight_box
        planned_drawing.highlight_box = (left + moved_x, top + moved_y, right + moved_x, bottom + moved_y)
    if planned_drawing.text_anchor is not None:
        planned_drawing.text_anchor = (planned_drawing.text_anchor[0] + moved_x, planned_drawing.text_anchor[1] + moved_y)


# MARK: - Board


class DrawingBoard(QObject):
    """Owns the canvases and the drawings on them. Main thread only."""

    # Emitted when the last drawing is gone (faded out or wiped).
    became_empty = Signal()

    def __init__(self, top_layer_keeper: TopLayerKeeper | None = None) -> None:
        super().__init__()
        # Keeps the canvases above the taskbar, just under the buddy.
        self.top_layer_keeper = top_layer_keeper
        self.planned_drawings: list[PlannedDrawing] = []
        self.canvas_windows_by_screen: dict[tuple[int, int, int, int], DrawingCanvasWindow] = {}
        self.fade_out_start_time: float | None = None
        self.handwriting_font_family = next(
            (family for family in HANDWRITING_FONT_FAMILIES if family in QFontDatabase.families()), "Segoe UI"
        )
        self.frame_timer = QTimer(self)
        self.frame_timer.setInterval(FRAME_INTERVAL_MILLISECONDS)
        self.frame_timer.timeout.connect(self._advance_frame)

    def play(self, planned_drawings: list[PlannedDrawing], speech_end_time: float) -> None:
        """Adds drawings to the board; they fade out a while after the speech ends."""
        if not planned_drawings:
            return
        self.planned_drawings.extend(planned_drawings)
        last_drawing_end_time = max(planned_drawing.end_time for planned_drawing in planned_drawings)
        self.fade_out_start_time = max(speech_end_time, last_drawing_end_time) + DRAWINGS_LINGER_AFTER_SPEECH_SECONDS
        for planned_drawing in planned_drawings:
            self._canvas_for(planned_drawing.screen_geometry).show_canvas()
        self.frame_timer.start()
        logger.info(
            "Drawing %d shape(s) over %.1f s",
            len(planned_drawings),
            last_drawing_end_time - min(planned_drawing.start_time for planned_drawing in planned_drawings),
        )

    def clear_now(self) -> None:
        had_drawings = bool(self.planned_drawings)
        self.planned_drawings = []
        self.fade_out_start_time = None
        self.frame_timer.stop()
        for canvas_window in self.canvas_windows_by_screen.values():
            canvas_window.hide()
        if had_drawings:
            self.became_empty.emit()

    @property
    def has_drawings(self) -> bool:
        return bool(self.planned_drawings)

    def move_drawings(self, moved_x: float, moved_y: float) -> None:
        """Shifts every drawing, so marks stay on their content when the page scrolls or the window is dragged."""
        for planned_drawing in self.planned_drawings:
            move_planned_drawing(planned_drawing, moved_x, moved_y)
        for canvas_window in self.canvas_windows_by_screen.values():
            if canvas_window.isVisible():
                canvas_window.update()

    @property
    def board_opacity(self) -> float:
        if self.fade_out_start_time is None:
            return 1.0
        return max(0.0, min(1.0, 1.0 - (time.monotonic() - self.fade_out_start_time) / FADE_OUT_SECONDS))

    def drawings_visible_on(self, screen_geometry: QRect, current_time: float) -> list[PlannedDrawing]:
        """Drawings that have started on this screen and haven't been wiped by a later "clear"."""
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
        ]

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
            # Also reached when a delayed wake-up fires after the board was already wiped.
            self.frame_timer.stop()
            return
        if self.fade_out_start_time is not None and current_time >= self.fade_out_start_time + FADE_OUT_SECONDS:
            self.clear_now()
            return

        is_still_drawing = any(planned_drawing.end_time >= current_time for planned_drawing in self.planned_drawings)
        is_fading = self.fade_out_start_time is not None and current_time >= self.fade_out_start_time
        if is_still_drawing or is_fading:
            for canvas_window in self.canvas_windows_by_screen.values():
                if canvas_window.isVisible():
                    canvas_window.update()
        elif self.fade_out_start_time is not None:
            # Nothing moves until the fade starts; wake up just in time for it.
            self.frame_timer.stop()
            QTimer.singleShot(
                max(0, int((self.fade_out_start_time - current_time) * 1000)), self.frame_timer.start
            )


class DrawingCanvasWindow(QWidget):
    """A transparent, click-through sheet over one monitor that paints the board's drawings for that monitor."""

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
        self._exclude_from_screen_capture()

    def paintEvent(self, paint_event) -> None:
        current_time = time.monotonic()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(self.drawing_board.board_opacity)
        # Drawings are in global logical coordinates; this window starts at the screen's corner.
        painter.translate(-self.screen_geometry.x(), -self.screen_geometry.y())
        visible_drawings = self.drawing_board.drawings_visible_on(self.screen_geometry, current_time)
        # Highlighter goes under the ink, whatever order it was drawn in, so it never mutes a note.
        visible_drawings.sort(key=lambda planned_drawing: 0 if planned_drawing.kind == "highlight" else 1)
        for planned_drawing in visible_drawings:
            drawing_progress = planned_drawing.progress_at(current_time)
            if planned_drawing.kind == "strokes":
                self._paint_strokes(painter, planned_drawing, drawing_progress)
            elif planned_drawing.kind == "highlight":
                self._paint_highlight(painter, planned_drawing, drawing_progress)
            elif planned_drawing.kind == "text":
                self._paint_handwriting(painter, planned_drawing, drawing_progress)
        painter.end()

    @staticmethod
    def _edge_color(color_name: str) -> QColor:
        edge_color = QColor("#FFFFFF") if color_name in COLORS_WITH_LIGHT_EDGE else QColor("#000000")
        edge_color.setAlpha(EDGE_ALPHA)
        return edge_color

    @staticmethod
    def _rounded_pen(color: QColor, width: float) -> QPen:
        pen = QPen(color, width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return pen

    def _paint_strokes(self, painter: QPainter, planned_drawing: PlannedDrawing, drawing_progress: float) -> None:
        # The pen covers the strokes in order; the current one is drawn only as far as the pen has got.
        remaining_length = drawing_progress * sum(stroke_length(stroke) for stroke in planned_drawing.strokes)
        visible_paths: list[QPainterPath] = []
        for stroke in planned_drawing.strokes:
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

        # All edges first, then all colour, so where strokes cross the edge never cuts through the colour.
        edge_pen = self._rounded_pen(
            self._edge_color(planned_drawing.color_name), planned_drawing.pen_width + EDGE_EXTRA_WIDTH_IN_PIXELS
        )
        color_pen = self._rounded_pen(DRAWING_COLORS[planned_drawing.color_name], planned_drawing.pen_width)
        for pen in (edge_pen, color_pen):
            for stroke_path in visible_paths:
                painter.strokePath(stroke_path, pen)

    def _paint_highlight(self, painter: QPainter, planned_drawing: PlannedDrawing, drawing_progress: float) -> None:
        left, top, right, bottom = planned_drawing.highlight_box
        # Swiped on from left to right like a highlighter pen.
        highlight_color = QColor(DRAWING_COLORS[planned_drawing.color_name])
        highlight_color.setAlpha(HIGHLIGHT_ALPHA)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(highlight_color)
        painter.drawRoundedRect(QRectF(left, top, (right - left) * drawing_progress, bottom - top), 4, 4)
        painter.restore()

    def _paint_handwriting(self, painter: QPainter, planned_drawing: PlannedDrawing, drawing_progress: float) -> None:
        visible_character_count = math.ceil(len(planned_drawing.text) * drawing_progress)
        visible_text = planned_drawing.text[:visible_character_count]
        if not visible_text:
            return
        handwriting_font = QFont(self.drawing_board.handwriting_font_family)
        handwriting_font.setPixelSize(planned_drawing.text_pixel_size)
        handwriting_font.setWeight(QFont.Weight.Bold)
        font_metrics = QFontMetricsF(handwriting_font)
        anchor_x, anchor_y = planned_drawing.text_anchor
        # The anchor is the note's left edge at its vertical middle.
        baseline_y = anchor_y + (font_metrics.ascent() - font_metrics.descent()) / 2
        text_path = QPainterPath()
        text_path.addText(QPointF(anchor_x, baseline_y), handwriting_font, visible_text)
        painter.strokePath(
            text_path, self._rounded_pen(self._edge_color(planned_drawing.color_name), EDGE_EXTRA_WIDTH_IN_PIXELS + 1)
        )
        painter.fillPath(text_path, DRAWING_COLORS[planned_drawing.color_name])

    def _exclude_from_screen_capture(self) -> None:
        if self.has_applied_capture_exclusion or sys.platform != "win32":
            return
        if ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), WINDOWS_DISPLAY_AFFINITY_EXCLUDE_FROM_CAPTURE):
            self.has_applied_capture_exclusion = True
        else:
            logger.warning("SetWindowDisplayAffinity failed; drawings may appear in screenshots")
