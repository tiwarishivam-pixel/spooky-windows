"""
Spooky's whiteboard: paints Claude's visual explanation over the screen, each
piece appearing as its words are spoken, plus live captions of the voice.

One transparent, click-through, always-on-top canvas covers each monitor that
has something on it. Like the buddy, the canvases are kept out of screenshots,
so the next question sees the screen without old scribbles. Canvases only
repaint while something moves (a stroke being drawn, captions, a fade), so a
finished drawing costs nothing.

What gets drawn is decided in drawing_planner.py; this file paints it:
glowing hand-drawn ink, a frosted glass board, typeset maths, step badges, a
spotlight, a zoom lens, and captions. It also tells the buddy where the "pen"
is, so the pointer can move with each stroke like a teacher's hand.

Drawings stay while Spooky talks and a while after, then fade out. Pressing the
push-to-talk shortcut again wipes them at once.
"""

import bisect
import logging
import math
import time

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QWidget

from spooky.ui.drawing_planner import DRAWING_COLORS, PlannedDrawing, move_planned_drawing
from spooky.ui.hand_drawn_strokes import distance_between, stroke_length
from spooky.ui.window_layering import TopLayerKeeper, exclude_from_screen_capture

logger = logging.getLogger(__name__)

FRAME_INTERVAL_MILLISECONDS = 16

# Dark inks get a light edge, light inks a dark one, so every stroke stands
# out from whatever it is drawn over.
COLORS_WITH_LIGHT_EDGE = {"black", "blue", "purple"}
EDGE_ALPHA = 120
EDGE_EXTRA_WIDTH_IN_PIXELS = 3.0
# The soft halo of light around each stroke.
GLOW_ALPHA = 55
GLOW_WIDTH_FACTOR = 3.4
HIGHLIGHT_ALPHA = 80
SPOTLIGHT_DIM_ALPHA = 170
SPOTLIGHT_PADDING_IN_PIXELS = 12.0

# Windows ships these handwriting fonts; the first one installed is used.
HANDWRITING_FONT_FAMILIES = ["Ink Free", "Segoe Print", "Comic Sans MS"]
INTERFACE_FONT_FAMILY = "Segoe UI"

BOARD_CORNER_RADIUS = 18.0
GLASS_TINT_TOP = QColor(16, 20, 34, 214)
GLASS_TINT_BOTTOM = QColor(8, 10, 20, 228)
GLASS_EDGE_START = QColor("#2EE6FF")
GLASS_EDGE_END = QColor("#B15CFF")
BOARD_TITLE_COLOR = QColor("#E8F7FF")

# The pen waits at the next drawing's start if it begins within this long;
# for longer gaps the buddy goes back to the mouse in between.
PEN_LOOKAHEAD_SECONDS = 2.5

# After the last word, drawings stay this long before fading out.
DRAWINGS_LINGER_AFTER_SPEECH_SECONDS = 15.0
FADE_OUT_SECONDS = 0.8

CAPTION_FONT_PIXEL_SIZE = 18
CAPTION_MAXIMUM_WIDTH_SHARE = 0.62
CAPTION_FADE_SECONDS = 0.25
CAPTION_LINGER_SECONDS = 1.0
CAPTION_SPOKEN_COLOR = QColor("#FFFFFF")
CAPTION_UPCOMING_COLOR = QColor(255, 255, 255, 120)


def _ease_out(progress: float) -> float:
    return 1 - (1 - progress) ** 3


class _Captions:
    """The words being spoken right now, timed by the speech's character timings."""

    def __init__(
        self,
        spoken_text: str,
        playback_start_time: float,
        duration_seconds: float,
        character_start_seconds: tuple[float, ...],
        screen_geometry: QRect,
        available_geometry: QRect,
    ) -> None:
        self.spoken_text = spoken_text
        self.playback_start_time = playback_start_time
        self.playback_end_time = playback_start_time + duration_seconds
        self.character_start_seconds = list(character_start_seconds)
        self.screen_geometry = screen_geometry
        self.available_geometry = available_geometry

    @property
    def hide_time(self) -> float:
        return self.playback_end_time + CAPTION_LINGER_SECONDS

    def spoken_character_count(self, current_time: float) -> int:
        elapsed_seconds = current_time - self.playback_start_time
        if self.character_start_seconds:
            return bisect.bisect_right(self.character_start_seconds, elapsed_seconds)
        duration_seconds = max(0.01, self.playback_end_time - self.playback_start_time)
        return round(len(self.spoken_text) * min(1.0, elapsed_seconds / duration_seconds))

    def opacity(self, current_time: float) -> float:
        fade_in = (current_time - self.playback_start_time) / CAPTION_FADE_SECONDS
        fade_out = (self.hide_time - current_time) / CAPTION_FADE_SECONDS
        return max(0.0, min(1.0, fade_in, fade_out))


class DrawingBoard(QObject):
    """Owns the canvases, the drawings and the captions on them. Main thread only."""

    # Emitted when the last drawing is gone (faded out or wiped).
    became_empty = Signal()

    def __init__(self, top_layer_keeper: TopLayerKeeper | None = None) -> None:
        super().__init__()
        # Keeps the canvases above the taskbar, just under the buddy.
        self.top_layer_keeper = top_layer_keeper
        self.planned_drawings: list[PlannedDrawing] = []
        self.captions: _Captions | None = None
        self.canvas_windows_by_screen: dict[tuple[int, int, int, int], DrawingCanvasWindow] = {}
        self.fade_out_start_time: float | None = None
        available_families = QFontDatabase.families()
        self.handwriting_font_family = next(
            (family for family in HANDWRITING_FONT_FAMILIES if family in available_families), INTERFACE_FONT_FAMILY
        )
        self.frame_timer = QTimer(self)
        self.frame_timer.setInterval(FRAME_INTERVAL_MILLISECONDS)
        self.frame_timer.timeout.connect(self._advance_frame)

    # MARK: Public API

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
            "Drawing %d piece(s) over %.1f s",
            len(planned_drawings),
            last_drawing_end_time - min(planned_drawing.start_time for planned_drawing in planned_drawings),
        )

    def show_captions(
        self,
        spoken_text: str,
        playback_start_time: float,
        duration_seconds: float,
        character_start_seconds: tuple[float, ...],
        screen_geometry: QRect,
        available_geometry: QRect,
    ) -> None:
        self.captions = _Captions(
            spoken_text, playback_start_time, duration_seconds, character_start_seconds, QRect(screen_geometry), QRect(available_geometry)
        )
        self._canvas_for(screen_geometry).show_canvas()
        self.frame_timer.start()

    def clear_now(self) -> None:
        had_drawings = bool(self.planned_drawings)
        self.planned_drawings = []
        self.captions = None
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
        """Shifts the marks on the page, so they stay on their content when it scrolls or the window is dragged."""
        for planned_drawing in self.planned_drawings:
            move_planned_drawing(planned_drawing, moved_x, moved_y)
        for canvas_window in self.canvas_windows_by_screen.values():
            if canvas_window.isVisible():
                canvas_window.update()

    def pen_position(self, current_time: float) -> QPointF | None:
        """
        Where the pen is, in global logical pixels: on the tip of what is being
        drawn, or already waiting where the next drawing starts if that is only
        a moment away. None when there is nothing to draw for a while.
        """
        penned_drawings = [
            planned_drawing
            for planned_drawing in self.planned_drawings
            if planned_drawing.kind in ("strokes", "text", "image", "badge", "highlight")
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
        if planned_drawing.kind == "strokes":
            return _point_along_strokes(planned_drawing.strokes, progress)
        if planned_drawing.kind == "badge":
            return QPointF(*planned_drawing.badge_center)
        if planned_drawing.kind == "highlight":
            left, top, right, bottom = planned_drawing.box
            return QPointF(left + (right - left) * progress, (top + bottom) / 2)
        if planned_drawing.kind == "image":
            left, top, width, height = planned_drawing.image_rectangle
            return QPointF(left + width * progress, top + height / 2)
        anchor_x, anchor_y = planned_drawing.text_anchor
        written_width = QFontMetricsF(self.handwriting_font(planned_drawing.text_pixel_size)).horizontalAdvance(
            planned_drawing.text[: math.ceil(len(planned_drawing.text) * progress)]
        )
        return QPointF(anchor_x + written_width, anchor_y)

    def handwriting_font(self, pixel_size: int) -> QFont:
        handwriting_font = QFont(self.handwriting_font_family)
        handwriting_font.setPixelSize(pixel_size)
        handwriting_font.setWeight(QFont.Weight.Bold)
        return handwriting_font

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
            # A clear wipes the page marks; the board itself stays up for the next stage.
            and (latest_clear_time < planned_drawing.start_time or planned_drawing.kind == "board")
            and planned_drawing.start_time <= current_time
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
        if self.captions is not None and current_time >= self.captions.hide_time:
            self.captions = None
        if not self.planned_drawings and self.captions is None:
            # Nothing left (also reached when a delayed wake-up fires after a wipe).
            self.frame_timer.stop()
            for canvas_window in self.canvas_windows_by_screen.values():
                canvas_window.hide()
            return
        if self.fade_out_start_time is not None and current_time >= self.fade_out_start_time + FADE_OUT_SECONDS:
            had_drawings = bool(self.planned_drawings)
            self.planned_drawings = []
            self.fade_out_start_time = None
            if had_drawings:
                self.became_empty.emit()
            return

        is_still_drawing = any(planned_drawing.end_time >= current_time for planned_drawing in self.planned_drawings)
        is_fading = self.fade_out_start_time is not None and current_time >= self.fade_out_start_time
        if is_still_drawing or is_fading or self.captions is not None:
            for canvas_window in self.canvas_windows_by_screen.values():
                if canvas_window.isVisible():
                    canvas_window.update()
        elif self.fade_out_start_time is not None:
            # Nothing moves until the fade starts; wake up just in time for it.
            self.frame_timer.stop()
            QTimer.singleShot(max(0, int((self.fade_out_start_time - current_time) * 1000)), self.frame_timer.start)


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
        if not self.has_applied_capture_exclusion:
            self.has_applied_capture_exclusion = exclude_from_screen_capture(self)
            if not self.has_applied_capture_exclusion:
                logger.warning("SetWindowDisplayAffinity failed; drawings may appear in screenshots")

    # MARK: Painting

    def paintEvent(self, paint_event) -> None:
        current_time = time.monotonic()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        # Drawings are in global logical coordinates; this window starts at the screen's corner.
        painter.translate(-self.screen_geometry.x(), -self.screen_geometry.y())

        painter.save()
        painter.setOpacity(self.drawing_board.board_opacity)
        visible_drawings = self.drawing_board.drawings_visible_on(self.screen_geometry, current_time)
        # Layers: spotlight dims the page, the board sits on it, highlighter goes under the ink.
        layer_order = {"spotlight": 0, "board": 1, "highlight": 2}
        visible_drawings.sort(key=lambda drawing: (layer_order.get(drawing.kind, 3), drawing.start_time))
        painters_by_kind = {
            "strokes": self._paint_strokes,
            "highlight": self._paint_highlight,
            "text": self._paint_handwriting,
            "image": self._paint_image,
            "badge": self._paint_badge,
            "spotlight": self._paint_spotlight,
            "board": self._paint_glass_board,
        }
        for planned_drawing in visible_drawings:
            painters_by_kind[planned_drawing.kind](painter, planned_drawing, planned_drawing.progress_at(current_time))
        painter.restore()

        captions = self.drawing_board.captions
        if captions is not None and captions.screen_geometry == self.screen_geometry:
            self._paint_captions(painter, captions, current_time)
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

        ink_color = DRAWING_COLORS[planned_drawing.color_name]
        glow_color = QColor(ink_color)
        glow_color.setAlpha(GLOW_ALPHA)
        # Glow, then the contrasting edge, then the ink, each over all strokes, so
        # where strokes cross no edge ever cuts through the ink.
        pens = [
            self._rounded_pen(glow_color, planned_drawing.pen_width * GLOW_WIDTH_FACTOR),
            self._rounded_pen(self._edge_color(planned_drawing.color_name), planned_drawing.pen_width + EDGE_EXTRA_WIDTH_IN_PIXELS),
            self._rounded_pen(ink_color, planned_drawing.pen_width),
        ]
        for pen in pens:
            for stroke_path in visible_paths:
                painter.strokePath(stroke_path, pen)

    def _paint_highlight(self, painter: QPainter, planned_drawing: PlannedDrawing, drawing_progress: float) -> None:
        left, top, right, bottom = planned_drawing.box
        # Swiped on from left to right like a highlighter pen.
        highlight_color = QColor(DRAWING_COLORS[planned_drawing.color_name])
        highlight_color.setAlpha(HIGHLIGHT_ALPHA)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(highlight_color)
        painter.drawRoundedRect(QRectF(left, top, (right - left) * drawing_progress, bottom - top), 4, 4)
        painter.restore()

    def _paint_handwriting(self, painter: QPainter, planned_drawing: PlannedDrawing, drawing_progress: float) -> None:
        visible_text = planned_drawing.text[: math.ceil(len(planned_drawing.text) * drawing_progress)]
        if not visible_text:
            return
        handwriting_font = self.drawing_board.handwriting_font(planned_drawing.text_pixel_size)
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

    def _paint_image(self, painter: QPainter, planned_drawing: PlannedDrawing, drawing_progress: float) -> None:
        left, top, width, height = planned_drawing.image_rectangle
        image_area = QRectF(left, top, width, height)
        painter.save()
        if planned_drawing.image_frame == "lens":
            # A magnifier pops open from its centre with a glowing ring.
            scale = 0.6 + 0.4 * _ease_out(drawing_progress)
            painter.setOpacity(painter.opacity() * min(1.0, drawing_progress * 2))
            painter.translate(image_area.center())
            painter.scale(scale, scale)
            painter.translate(-image_area.center())
            lens_path = QPainterPath()
            lens_path.addEllipse(image_area)
            for shadow_step in range(4):
                painter.setPen(QPen(QColor(0, 0, 0, 40 - shadow_step * 8), 6 + shadow_step * 4))
                painter.drawEllipse(image_area)
            painter.setClipPath(lens_path)
            painter.drawImage(image_area, planned_drawing.image)
            painter.setClipping(False)
            painter.setPen(self._rounded_pen(QColor(GLASS_EDGE_START), 3.0))
            painter.drawEllipse(image_area)
            painter.restore()
            return

        if planned_drawing.image_frame == "plate":
            # A small glass chip behind a formula written on the page, so it reads over anything.
            plate_area = image_area.adjusted(-12, -8, 12, 8)
            painter.save()
            painter.setOpacity(painter.opacity() * min(1.0, drawing_progress * 3))
            painter.setPen(QPen(QColor(255, 255, 255, 50), 1.0))
            painter.setBrush(QColor(12, 16, 28, 205))
            painter.drawRoundedRect(plate_area, 10, 10)
            painter.restore()
        # Written in from left to right.
        painter.setClipRect(QRectF(left - 2, top - 4, width * drawing_progress + 4, height + 8))
        painter.drawImage(image_area, planned_drawing.image)
        painter.restore()

    def _paint_badge(self, painter: QPainter, planned_drawing: PlannedDrawing, drawing_progress: float) -> None:
        center = QPointF(*planned_drawing.badge_center)
        # Pops slightly past full size and settles, like a sticker slapped on.
        overshoot = 1.0 + 0.25 * math.sin(math.pi * drawing_progress) if drawing_progress < 1 else 1.0
        radius = planned_drawing.badge_radius * _ease_out(drawing_progress) * overshoot
        if radius <= 0.5:
            return
        badge_color = DRAWING_COLORS[planned_drawing.color_name]
        glow_color = QColor(badge_color)
        glow_color.setAlpha(70)
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow_color)
        painter.drawEllipse(center, radius * 1.6, radius * 1.6)
        painter.setBrush(badge_color)
        painter.setPen(QPen(QColor("#FFFFFF"), 2.0))
        painter.drawEllipse(center, radius, radius)
        if planned_drawing.badge_label:
            badge_font = QFont(INTERFACE_FONT_FAMILY)
            badge_font.setPixelSize(max(8, round(radius * 1.15)))
            badge_font.setWeight(QFont.Weight.Bold)
            painter.setFont(badge_font)
            painter.setPen(QColor("#FFFFFF") if planned_drawing.color_name not in ("yellow", "white", "cyan") else QColor("#111111"))
            painter.drawText(QRectF(center.x() - radius, center.y() - radius, radius * 2, radius * 2), Qt.AlignmentFlag.AlignCenter, planned_drawing.badge_label)
        painter.restore()

    def _paint_spotlight(self, painter: QPainter, planned_drawing: PlannedDrawing, drawing_progress: float) -> None:
        left, top, right, bottom = planned_drawing.box
        padding = SPOTLIGHT_PADDING_IN_PIXELS
        hole = QRectF(left - padding, top - padding, right - left + 2 * padding, bottom - top + 2 * padding)
        dimmed_area = QPainterPath()
        dimmed_area.addRect(QRectF(self.screen_geometry))
        hole_path = QPainterPath()
        hole_path.addRoundedRect(hole, 14, 14)
        dim_alpha = round(SPOTLIGHT_DIM_ALPHA * _ease_out(drawing_progress))
        painter.save()
        painter.fillPath(dimmed_area.subtracted(hole_path), QColor(0, 0, 0, dim_alpha))
        # A soft feathered rim, then a thin light edge, so the hole looks lit rather than cut out.
        for feather_step in range(1, 6):
            painter.setPen(QPen(QColor(0, 0, 0, max(0, dim_alpha // (feather_step + 1))), 3.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(hole.adjusted(-feather_step * 2, -feather_step * 2, feather_step * 2, feather_step * 2), 14, 14)
        rim_color = QColor(GLASS_EDGE_START)
        rim_color.setAlpha(round(160 * drawing_progress))
        painter.setPen(QPen(rim_color, 1.5))
        painter.drawRoundedRect(hole, 14, 14)
        painter.restore()

    def _paint_glass_board(self, painter: QPainter, planned_drawing: PlannedDrawing, drawing_progress: float) -> None:
        left, top, right, bottom = planned_drawing.box
        board_area = QRectF(left, top, right - left, bottom - top)
        eased_progress = _ease_out(drawing_progress)
        painter.save()
        painter.setOpacity(painter.opacity() * eased_progress)
        # Floats up into place, growing from 96% to full size.
        scale = 0.96 + 0.04 * eased_progress
        painter.translate(board_area.center())
        painter.scale(scale, scale)
        painter.translate(-board_area.center())
        painter.translate(0, 10 * (1 - eased_progress))

        for shadow_step in range(6):
            spread = 4 + shadow_step * 5
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 22 - shadow_step * 3))
            painter.drawRoundedRect(board_area.adjusted(-spread, -spread + 6, spread, spread + 6), BOARD_CORNER_RADIUS + spread, BOARD_CORNER_RADIUS + spread)

        board_shape = QPainterPath()
        board_shape.addRoundedRect(board_area, BOARD_CORNER_RADIUS, BOARD_CORNER_RADIUS)
        painter.setClipPath(board_shape)
        if planned_drawing.board_backdrop is not None:
            painter.drawImage(board_area, planned_drawing.board_backdrop)
        tint = QLinearGradient(board_area.topLeft(), board_area.bottomLeft())
        tint.setColorAt(0.0, GLASS_TINT_TOP)
        tint.setColorAt(1.0, GLASS_TINT_BOTTOM)
        painter.fillRect(board_area, QBrush(tint))
        # A faint sheen along the top, as on real glass.
        sheen = QLinearGradient(board_area.topLeft(), QPointF(board_area.left(), board_area.top() + 60))
        sheen.setColorAt(0.0, QColor(255, 255, 255, 26))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(board_area, QBrush(sheen))
        painter.setClipping(False)

        # A cyan-to-purple edge: two wide faint passes for the glow, then the crisp line.
        for glow_width, glow_alpha in ((7.0, 46), (3.5, 90), (1.4, 255)):
            edge = QLinearGradient(board_area.topLeft(), board_area.bottomRight())
            edge_start, edge_end = QColor(GLASS_EDGE_START), QColor(GLASS_EDGE_END)
            edge_start.setAlpha(glow_alpha)
            edge_end.setAlpha(glow_alpha)
            edge.setColorAt(0.0, edge_start)
            edge.setColorAt(1.0, edge_end)
            painter.setPen(QPen(QBrush(edge), glow_width))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(board_area, BOARD_CORNER_RADIUS, BOARD_CORNER_RADIUS)

        if planned_drawing.board_title:
            title_font = QFont(INTERFACE_FONT_FAMILY)
            title_font.setPixelSize(16)
            title_font.setWeight(QFont.Weight.DemiBold)
            title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.6)
            painter.setFont(title_font)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(GLASS_EDGE_START)
            painter.drawEllipse(QPointF(left + 24, top + 25), 4, 4)
            painter.setPen(BOARD_TITLE_COLOR)
            painter.drawText(QRectF(left + 36, top + 10, right - left - 60, 30), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, planned_drawing.board_title)
            painter.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
            painter.drawLine(QPointF(left + 18, top + 44), QPointF(right - 18, top + 44))
        painter.restore()

    def _paint_captions(self, painter: QPainter, captions: _Captions, current_time: float) -> None:
        opacity = captions.opacity(current_time)
        if opacity <= 0:
            return
        caption_font = QFont(INTERFACE_FONT_FAMILY)
        caption_font.setPixelSize(CAPTION_FONT_PIXEL_SIZE)
        caption_font.setWeight(QFont.Weight.DemiBold)
        font_metrics = QFontMetricsF(caption_font)
        available = captions.available_geometry
        maximum_line_width = available.width() * CAPTION_MAXIMUM_WIDTH_SHARE

        # Lay the whole text out in lines, then show the line being spoken and the next one.
        words = captions.spoken_text.split(" ")
        lines: list[list[tuple[str, int]]] = [[]]  # (word, its start index in the text)
        line_width = 0.0
        character_index = 0
        space_width = font_metrics.horizontalAdvance(" ")
        for word in words:
            word_width = font_metrics.horizontalAdvance(word)
            if lines[-1] and line_width + space_width + word_width > maximum_line_width:
                lines.append([])
                line_width = 0.0
            line_width += (space_width if lines[-1] else 0) + word_width
            lines[-1].append((word, character_index))
            character_index += len(word) + 1
        spoken_character_count = captions.spoken_character_count(current_time)
        current_line_index = 0
        for line_index, line_words in enumerate(lines):
            if line_words and line_words[0][1] <= spoken_character_count:
                current_line_index = line_index
        shown_lines = lines[current_line_index : current_line_index + 2]

        line_height = font_metrics.height() + 4
        widest_line = max(
            (font_metrics.horizontalAdvance(" ".join(word for word, _ in line_words)) for line_words in shown_lines), default=0
        )
        pill_width = widest_line + 44
        pill_height = line_height * len(shown_lines) + 22
        pill_left = available.x() + (available.width() - pill_width) / 2
        pill_top = available.y() + available.height() - pill_height - 26
        painter.save()
        painter.setOpacity(opacity)
        painter.setPen(QPen(QColor(255, 255, 255, 36), 1.0))
        painter.setBrush(QColor(10, 12, 22, 200))
        painter.drawRoundedRect(QRectF(pill_left, pill_top, pill_width, pill_height), pill_height / 2 if len(shown_lines) == 1 else 18, 18)
        painter.setFont(caption_font)
        text_top = pill_top + 11
        for line_words in shown_lines:
            line_text_width = font_metrics.horizontalAdvance(" ".join(word for word, _ in line_words))
            word_left = pill_left + (pill_width - line_text_width) / 2
            for word, word_start_index in line_words:
                # Each word lights up the moment the voice reaches it.
                painter.setPen(CAPTION_SPOKEN_COLOR if word_start_index < spoken_character_count else CAPTION_UPCOMING_COLOR)
                painter.drawText(QPointF(word_left, text_top + font_metrics.ascent()), word)
                word_left += font_metrics.horizontalAdvance(word) + space_width
            text_top += line_height
        painter.restore()
