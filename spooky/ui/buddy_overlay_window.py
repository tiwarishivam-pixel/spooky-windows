"""
The blue buddy that follows the mouse, shows a waveform while you talk, a
spinner while Claude thinks, and flies over to point at things.
Port of OverlayWindow.swift (BlueCursorView + OverlayWindowManager).

Design difference from macOS: instead of one full-screen transparent window
per monitor, this is one small click-through window that moves with the
buddy. Repainting a small window 60 times a second is far cheaper than
repainting whole screens, and it crosses monitors on its own.
"""

import ctypes
import enum
import logging
import math
import random
import sys
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from spooky.ui.design_system import (
    BUBBLE_TEXT_COLOR,
    BUDDY_OFFSET_FROM_MOUSE_X,
    BUDDY_OFFSET_FROM_MOUSE_Y,
    BUDDY_RESTING_ROTATION_DEGREES,
    BUDDY_TRIANGLE_SIZE,
    OVERLAY_CURSOR_BLUE,
)

logger = logging.getLogger(__name__)

FRAME_INTERVAL_MILLISECONDS = 16
# The small window is this big; the buddy's center sits at BUDDY_ANCHOR inside it.
OVERLAY_WINDOW_WIDTH = 380
OVERLAY_WINDOW_HEIGHT = 110
BUDDY_ANCHOR_IN_WINDOW = QPointF(40, 50)

NAVIGATION_POINTER_PHRASES = [
    "right here!",
    "this one!",
    "over here!",
    "click this!",
    "here it is!",
    "found it!",
]
WELCOME_MESSAGE = "hey! i'm spooky"
WELCOME_MESSAGE_DELAY_MILLISECONDS = 2000
LISTENING_BAR_PROFILE = [0.4, 0.7, 1.0, 0.7, 0.4]

# SetWindowDisplayAffinity flag that hides a window from screenshots and screen
# recording (Windows 10 2004+). Keeps the buddy out of what Claude sees.
WINDOWS_DISPLAY_AFFINITY_EXCLUDE_FROM_CAPTURE = 0x00000011


class CompanionVoiceState(enum.Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    RESPONDING = "responding"


class BuddyNavigationMode(enum.Enum):
    FOLLOWING_CURSOR = "following_cursor"
    NAVIGATING_TO_TARGET = "navigating_to_target"
    POINTING_AT_TARGET = "pointing_at_target"
    # Holding the pen: the buddy rides the tip of whatever is being drawn.
    DRAWING_WITH_PEN = "drawing_with_pen"


# How much of the gap to the pen tip the buddy closes each frame: quick enough
# to keep up with the stroke, smooth enough that jumps between strokes glide.
PEN_CHASE_FRACTION_PER_FRAME = 0.35


class BuddyOverlayWindow(QWidget):
    # Emitted when the buddy is back next to the mouse after pointing at something.
    navigation_finished = Signal()

    def __init__(self) -> None:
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
        self.resize(OVERLAY_WINDOW_WIDTH, OVERLAY_WINDOW_HEIGHT)

        self.voice_state = CompanionVoiceState.IDLE
        self.audio_power_level = 0.0

        # Buddy center in Qt global logical coordinates.
        self.buddy_position = self._mouse_following_position()
        self.navigation_mode = BuddyNavigationMode.FOLLOWING_CURSOR
        self.is_returning_to_cursor = False
        self.mouse_position_when_navigation_started = QPointF(QCursor.pos())
        self.triangle_rotation_degrees = BUDDY_RESTING_ROTATION_DEGREES
        self.buddy_flight_scale = 1.0
        # When the buddy landed on its target; drives the ring that pulses at the tip.
        self.pointing_start_time = 0.0

        self.bubble_text = ""
        self.bubble_opacity = 0.0
        self.bubble_scale = 1.0
        # Bumped whenever a bubble sequence starts, so stale timers from an older one do nothing.
        self.bubble_sequence_identifier = 0

        self.flight_start_position = QPointF()
        self.flight_control_point = QPointF()
        self.flight_end_position = QPointF()
        self.flight_start_time = 0.0
        self.flight_duration_seconds = 0.0
        self.flight_completion_callback = None

        self.target_window_opacity = 0.0
        self.has_applied_capture_exclusion = False
        # Asked every frame for where the drawing pen is (global logical), or None when nothing is being drawn.
        self.pen_position_provider = None

        self.frame_timer = QTimer(self)
        self.frame_timer.setInterval(FRAME_INTERVAL_MILLISECONDS)
        self.frame_timer.timeout.connect(self._advance_frame)

    # MARK: - Public API

    def show_buddy(self, play_welcome_message: bool, on_welcome_finished=None) -> None:
        self.buddy_position = self._mouse_following_position()
        self._move_window_to_buddy()
        self.setWindowOpacity(0.0)
        self.target_window_opacity = 1.0
        self.show()
        self._exclude_from_screen_capture()
        self.frame_timer.start()
        if play_welcome_message:
            # Let the buddy fade in first, then type "hey! i'm spooky", hold it, fade it.
            QTimer.singleShot(
                WELCOME_MESSAGE_DELAY_MILLISECONDS,
                lambda: self._show_bubble_sequence(WELCOME_MESSAGE, hold_seconds=2.0, on_finished=on_welcome_finished),
            )

    def show_short_message(self, message_text: str, hold_seconds: float = 3.0) -> None:
        """Types a brief note in the bubble next to the buddy, such as why it stopped."""
        if self.navigation_mode == BuddyNavigationMode.FOLLOWING_CURSOR:
            self._show_bubble_sequence(message_text, hold_seconds=hold_seconds, on_finished=None)

    def dismiss_bubble(self) -> None:
        if self.navigation_mode == BuddyNavigationMode.FOLLOWING_CURSOR:
            self._clear_bubble()

    def fade_out_and_hide(self) -> None:
        self.target_window_opacity = 0.0

    def hide_immediately(self) -> None:
        self.target_window_opacity = 0.0
        self.frame_timer.stop()
        self.hide()

    @property
    def is_showing(self) -> bool:
        return self.isVisible() and self.target_window_opacity > 0

    def set_voice_state(self, voice_state: CompanionVoiceState) -> None:
        self.voice_state = voice_state
        self.update()

    def set_audio_power_level(self, audio_power_level: float) -> None:
        self.audio_power_level = audio_power_level

    @property
    def is_busy_navigating(self) -> bool:
        return self.navigation_mode != BuddyNavigationMode.FOLLOWING_CURSOR

    def navigate_to_screen_point(self, target_global_position: QPointF, bubble_text: str | None) -> None:
        """Flies to the given point, says a short phrase, then flies back to the mouse."""
        # The buddy's position is the triangle's middle, so land it where the
        # resting triangle's tip touches the target exactly and the body sits
        # down-right of the element instead of covering it.
        tip_offset = self._triangle_tip_offset(BUDDY_RESTING_ROTATION_DEGREES)
        offset_target_position = target_global_position - tip_offset

        self.mouse_position_when_navigation_started = QPointF(QCursor.pos())
        self.navigation_mode = BuddyNavigationMode.NAVIGATING_TO_TARGET
        self.is_returning_to_cursor = False
        self._clear_bubble()

        phrase_to_show = bubble_text or random.choice(NAVIGATION_POINTER_PHRASES)
        self._start_bezier_flight(
            offset_target_position, on_complete=lambda: self._start_pointing_at_element(phrase_to_show)
        )

    def cancel_navigation(self) -> None:
        if self.navigation_mode != BuddyNavigationMode.FOLLOWING_CURSOR:
            self._finish_navigation_and_resume_following()

    def set_pen_position_provider(self, pen_position_provider) -> None:
        """While the provider returns a point, the buddy holds the pen and moves with each stroke being drawn."""
        self.pen_position_provider = pen_position_provider

    def _current_pen_position(self) -> QPointF | None:
        if self.pen_position_provider is None:
            return None
        return self.pen_position_provider(time.monotonic())

    def _advance_pen(self) -> None:
        pen_position = self._current_pen_position()
        if pen_position is None:
            # Done drawing: put the pen down and fly back to the mouse.
            self.mouse_position_when_navigation_started = QPointF(QCursor.pos())
            self.navigation_mode = BuddyNavigationMode.NAVIGATING_TO_TARGET
            self.is_returning_to_cursor = True
            self._start_bezier_flight(
                self._mouse_following_position(), on_complete=self._finish_navigation_and_resume_following
            )
            return
        # The triangle's tip is the nib, so the tip sits on the stroke, not the middle.
        nib_target = pen_position - self._triangle_tip_offset(BUDDY_RESTING_ROTATION_DEGREES)
        self.buddy_position += (nib_target - self.buddy_position) * PEN_CHASE_FRACTION_PER_FRAME

    # MARK: - Frame loop

    def _advance_frame(self) -> None:
        self._advance_window_fade()
        if not self.isVisible():
            return

        if self.navigation_mode == BuddyNavigationMode.NAVIGATING_TO_TARGET:
            if self.is_returning_to_cursor:
                # Only the return flight can be interrupted: if the user moves the
                # mouse away, snap straight back to following it.
                current_mouse_position = QPointF(QCursor.pos())
                distance_moved = math.hypot(
                    current_mouse_position.x() - self.mouse_position_when_navigation_started.x(),
                    current_mouse_position.y() - self.mouse_position_when_navigation_started.y(),
                )
                if distance_moved > 100:
                    self._finish_navigation_and_resume_following()
            if self.navigation_mode == BuddyNavigationMode.NAVIGATING_TO_TARGET:
                self._advance_bezier_flight()
        elif self.navigation_mode == BuddyNavigationMode.FOLLOWING_CURSOR:
            if self._current_pen_position() is not None:
                self.navigation_mode = BuddyNavigationMode.DRAWING_WITH_PEN
                self._clear_bubble()
            else:
                following_position = self._mouse_following_position()
                # At rest with nothing animating, there's nothing to repaint: this is what
                # keeps Spooky off the CPU while it waits. The state and bubble are checked
                # because the waveform, spinner and typing bubble all move on their own.
                is_still = following_position == self.buddy_position
                if (
                    is_still
                    and self.voice_state in (CompanionVoiceState.IDLE, CompanionVoiceState.RESPONDING)
                    and not self.bubble_text
                    and abs(self.windowOpacity() - self.target_window_opacity) < 0.01
                ):
                    return
                self.buddy_position = following_position
        if self.navigation_mode == BuddyNavigationMode.DRAWING_WITH_PEN:
            self._advance_pen()

        self._move_window_to_buddy()
        self.update()

    def _advance_window_fade(self) -> None:
        current_opacity = self.windowOpacity()
        if abs(current_opacity - self.target_window_opacity) < 0.01:
            if self.target_window_opacity == 0.0 and self.isVisible():
                self.frame_timer.stop()
                self.hide()
            return
        fade_step = 0.08 if self.target_window_opacity > current_opacity else -0.06
        next_opacity = max(0.0, min(1.0, current_opacity + fade_step))
        self.setWindowOpacity(next_opacity)
        if next_opacity == 0.0 and self.target_window_opacity == 0.0:
            self.frame_timer.stop()
            self.hide()

    def _mouse_following_position(self) -> QPointF:
        mouse_position = QCursor.pos()
        return QPointF(
            mouse_position.x() + BUDDY_OFFSET_FROM_MOUSE_X,
            mouse_position.y() + BUDDY_OFFSET_FROM_MOUSE_Y,
        )

    def _move_window_to_buddy(self) -> None:
        window_left = round(self.buddy_position.x() - BUDDY_ANCHOR_IN_WINDOW.x())
        window_top = round(self.buddy_position.y() - BUDDY_ANCHOR_IN_WINDOW.y())
        if self.x() != window_left or self.y() != window_top:
            self.move(window_left, window_top)

    # MARK: - Flight animation

    def _start_bezier_flight(self, destination: QPointF, on_complete) -> None:
        start_position = QPointF(self.buddy_position)
        distance = math.hypot(destination.x() - start_position.x(), destination.y() - start_position.y())

        # Short hops are quick, long flights more dramatic: 0.6 s to 1.4 s.
        self.flight_duration_seconds = min(max(distance / 800.0, 0.6), 1.4)
        # Lift the curve's middle upward so the buddy flies in an arc.
        arc_height = min(distance * 0.2, 80.0)
        self.flight_control_point = QPointF(
            (start_position.x() + destination.x()) / 2.0,
            (start_position.y() + destination.y()) / 2.0 - arc_height,
        )
        self.flight_start_position = start_position
        self.flight_end_position = destination
        self.flight_start_time = time.monotonic()
        self.flight_completion_callback = on_complete

    def _advance_bezier_flight(self) -> None:
        linear_progress = (time.monotonic() - self.flight_start_time) / self.flight_duration_seconds
        if linear_progress >= 1.0:
            self.buddy_position = QPointF(self.flight_end_position)
            self.buddy_flight_scale = 1.0
            completion_callback = self.flight_completion_callback
            self.flight_completion_callback = None
            if completion_callback is not None:
                completion_callback()
            return

        # Smoothstep ease-in-out: 3t^2 - 2t^3
        eased_progress = linear_progress * linear_progress * (3.0 - 2.0 * linear_progress)
        one_minus_t = 1.0 - eased_progress
        start, control, end = self.flight_start_position, self.flight_control_point, self.flight_end_position

        # Quadratic bezier: B(t) = (1-t)^2 P0 + 2(1-t)t P1 + t^2 P2
        self.buddy_position = QPointF(
            one_minus_t * one_minus_t * start.x() + 2 * one_minus_t * eased_progress * control.x() + eased_progress * eased_progress * end.x(),
            one_minus_t * one_minus_t * start.y() + 2 * one_minus_t * eased_progress * control.y() + eased_progress * eased_progress * end.y(),
        )

        # Face the direction of travel: tangent B'(t) = 2(1-t)(P1-P0) + 2t(P2-P1).
        # +90 degrees because the triangle's tip points up at 0 degrees.
        tangent_x = 2 * one_minus_t * (control.x() - start.x()) + 2 * eased_progress * (end.x() - control.x())
        tangent_y = 2 * one_minus_t * (control.y() - start.y()) + 2 * eased_progress * (end.y() - control.y())
        self.triangle_rotation_degrees = math.degrees(math.atan2(tangent_y, tangent_x)) + 90.0

        # Grow to about 1.3x at the top of the arc, back to 1x on landing.
        self.buddy_flight_scale = 1.0 + math.sin(linear_progress * math.pi) * 0.3

    def _start_pointing_at_element(self, phrase_to_show: str) -> None:
        self.navigation_mode = BuddyNavigationMode.POINTING_AT_TARGET
        self.triangle_rotation_degrees = BUDDY_RESTING_ROTATION_DEGREES
        self.pointing_start_time = time.monotonic()
        self._show_bubble_sequence(phrase_to_show, hold_seconds=3.0, on_finished=self._start_flying_back_to_cursor)

    def _start_flying_back_to_cursor(self) -> None:
        if self.navigation_mode != BuddyNavigationMode.POINTING_AT_TARGET:
            return
        self.mouse_position_when_navigation_started = QPointF(QCursor.pos())
        self.navigation_mode = BuddyNavigationMode.NAVIGATING_TO_TARGET
        self.is_returning_to_cursor = True
        self._start_bezier_flight(
            self._mouse_following_position(), on_complete=self._finish_navigation_and_resume_following
        )

    def _finish_navigation_and_resume_following(self) -> None:
        self.navigation_mode = BuddyNavigationMode.FOLLOWING_CURSOR
        self.is_returning_to_cursor = False
        self.flight_completion_callback = None
        self.triangle_rotation_degrees = BUDDY_RESTING_ROTATION_DEGREES
        self.buddy_flight_scale = 1.0
        self._clear_bubble()
        self.navigation_finished.emit()

    # MARK: - Speech bubble

    def _clear_bubble(self) -> None:
        self.bubble_sequence_identifier += 1
        self.bubble_text = ""
        self.bubble_opacity = 0.0
        self.bubble_scale = 1.0

    def _show_bubble_sequence(self, phrase: str, hold_seconds: float, on_finished) -> None:
        """Types the phrase one character at a time, holds it, fades it, then calls on_finished."""
        self._clear_bubble()
        sequence_identifier = self.bubble_sequence_identifier
        self.bubble_opacity = 1.0
        self.bubble_scale = 0.5

        def type_next_character(character_index: int) -> None:
            if sequence_identifier != self.bubble_sequence_identifier:
                return
            if character_index >= len(phrase):
                QTimer.singleShot(int(hold_seconds * 1000), fade_out_bubble)
                return
            self.bubble_text += phrase[character_index]
            if character_index == 0:
                self.bubble_scale = 1.0
            # 30-60 ms per character feels like natural speech rhythm.
            QTimer.singleShot(random.randint(30, 60), lambda: type_next_character(character_index + 1))

        def fade_out_bubble() -> None:
            if sequence_identifier != self.bubble_sequence_identifier:
                return
            self.bubble_opacity = 0.0
            if on_finished is not None:
                QTimer.singleShot(500, on_finished)

        type_next_character(0)

    # MARK: - Painting

    def paintEvent(self, paint_event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # The buddy always draws at the anchor; the window itself is what moves.
        if self.voice_state == CompanionVoiceState.LISTENING and not self.is_busy_navigating:
            self._paint_listening_waveform(painter)
        elif self.voice_state == CompanionVoiceState.PROCESSING and not self.is_busy_navigating:
            self._paint_processing_spinner(painter)
        else:
            if self.navigation_mode == BuddyNavigationMode.POINTING_AT_TARGET:
                self._paint_target_ring(painter)
            self._paint_triangle(painter)

        if self.bubble_text and self.bubble_opacity > 0:
            self._paint_speech_bubble(painter)

        painter.end()

    @staticmethod
    def _triangle_tip_offset(rotation_degrees: float) -> QPointF:
        """Where the triangle's tip sits relative to the buddy's position, at the given rotation and normal size."""
        tip_distance_from_middle = BUDDY_TRIANGLE_SIZE * 0.6
        rotation_radians = math.radians(rotation_degrees)
        # The unrotated tip is straight up, (0, -distance); this is Qt's clockwise
        # rotation of that point, matching painter.rotate() in _paint_triangle.
        return QPointF(
            tip_distance_from_middle * math.sin(rotation_radians),
            -tip_distance_from_middle * math.cos(rotation_radians),
        )

    def _paint_target_ring(self, painter: QPainter) -> None:
        # A ring that keeps growing out of the exact spot the tip is touching and
        # fading, so it's obvious which element is meant even next to its neighbours.
        ring_period_seconds = 1.2
        ring_progress = ((time.monotonic() - self.pointing_start_time) % ring_period_seconds) / ring_period_seconds
        ring_center = BUDDY_ANCHOR_IN_WINDOW + self._triangle_tip_offset(BUDDY_RESTING_ROTATION_DEGREES)
        ring_radius = 3.0 + 13.0 * ring_progress
        ring_color = QColor(OVERLAY_CURSOR_BLUE)
        ring_color.setAlpha(round(200 * (1.0 - ring_progress)))
        painter.save()
        painter.setPen(QPen(ring_color, 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(ring_center, ring_radius, ring_radius)
        painter.restore()

    def _triangle_path(self) -> QPainterPath:
        half_width = BUDDY_TRIANGLE_SIZE * 0.55
        triangle_path = QPainterPath()
        triangle_path.moveTo(0, -BUDDY_TRIANGLE_SIZE * 0.6)
        triangle_path.lineTo(half_width, BUDDY_TRIANGLE_SIZE * 0.4)
        triangle_path.lineTo(-half_width, BUDDY_TRIANGLE_SIZE * 0.4)
        triangle_path.closeSubpath()
        return triangle_path

    def _paint_triangle(self, painter: QPainter) -> None:
        painter.save()
        painter.translate(BUDDY_ANCHOR_IN_WINDOW)
        painter.rotate(self.triangle_rotation_degrees)
        painter.scale(self.buddy_flight_scale, self.buddy_flight_scale)

        triangle_path = self._triangle_path()
        # Soft glow: a few wide translucent strokes under the solid triangle.
        for glow_width, glow_alpha in ((10, 30), (6, 55), (3, 90)):
            glow_color = QColor(OVERLAY_CURSOR_BLUE)
            glow_color.setAlpha(glow_alpha)
            glow_pen = QPen(glow_color, glow_width)
            glow_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.strokePath(triangle_path, glow_pen)
        painter.fillPath(triangle_path, OVERLAY_CURSOR_BLUE)
        painter.restore()

    def _paint_listening_waveform(self, painter: QPainter) -> None:
        bar_width = 3.0
        bar_spacing = 2.5
        maximum_bar_height = 22.0
        total_width = len(LISTENING_BAR_PROFILE) * bar_width + (len(LISTENING_BAR_PROFILE) - 1) * bar_spacing
        first_bar_left = BUDDY_ANCHOR_IN_WINDOW.x() - total_width / 2

        # Same easing as the Swift version so quiet speech still moves the bars.
        normalized_power = max(self.audio_power_level - 0.008, 0.0)
        eased_power = math.pow(min(normalized_power * 2.85, 1.0), 0.76)
        animation_time = time.monotonic()

        for bar_index, bar_profile in enumerate(LISTENING_BAR_PROFILE):
            animation_phase = animation_time * 3.6 + bar_index * 0.35
            idle_wobble = 0.18 + 0.08 * math.sin(animation_phase)
            bar_height = max(4.0, maximum_bar_height * bar_profile * max(idle_wobble, eased_power))
            bar_rectangle = QRectF(
                first_bar_left + bar_index * (bar_width + bar_spacing),
                BUDDY_ANCHOR_IN_WINDOW.y() - bar_height / 2,
                bar_width,
                bar_height,
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(OVERLAY_CURSOR_BLUE)
            painter.drawRoundedRect(bar_rectangle, bar_width / 2, bar_width / 2)

    def _paint_processing_spinner(self, painter: QPainter) -> None:
        spinner_radius = 8.0
        spinner_rectangle = QRectF(
            BUDDY_ANCHOR_IN_WINDOW.x() - spinner_radius,
            BUDDY_ANCHOR_IN_WINDOW.y() - spinner_radius,
            spinner_radius * 2,
            spinner_radius * 2,
        )
        spinner_pen = QPen(OVERLAY_CURSOR_BLUE, 2.5)
        spinner_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(spinner_pen)
        # One turn every 0.8 s, drawn as a 70% arc.
        start_angle_degrees = -(time.monotonic() % 0.8) / 0.8 * 360.0
        painter.drawArc(spinner_rectangle, int(start_angle_degrees * 16), int(252 * 16))

    def _paint_speech_bubble(self, painter: QPainter) -> None:
        # Matches the original bubble: 11 pt medium text, 8/4 padding, 6 px corners.
        bubble_font = QFont("Segoe UI")
        bubble_font.setPixelSize(12)
        bubble_font.setWeight(QFont.Weight.Medium)
        font_metrics = QFontMetrics(bubble_font)
        horizontal_padding, vertical_padding = 8, 4
        text_width = font_metrics.horizontalAdvance(self.bubble_text)
        bubble_width = text_width + horizontal_padding * 2
        bubble_height = font_metrics.height() + vertical_padding * 2

        bubble_left = BUDDY_ANCHOR_IN_WINDOW.x() + 16
        bubble_top = BUDDY_ANCHOR_IN_WINDOW.y() - bubble_height - 2

        painter.save()
        painter.setOpacity(self.bubble_opacity)
        # Scale-bounce from the bubble's left edge when the first character appears.
        painter.translate(bubble_left, bubble_top + bubble_height / 2)
        painter.scale(self.bubble_scale, self.bubble_scale)
        painter.translate(0, -bubble_height / 2)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(OVERLAY_CURSOR_BLUE)
        painter.drawRoundedRect(QRectF(0, 0, bubble_width, bubble_height), 6, 6)

        painter.setFont(bubble_font)
        painter.setPen(BUBBLE_TEXT_COLOR)
        painter.drawText(
            QRectF(horizontal_padding, vertical_padding, text_width + 1, font_metrics.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.bubble_text,
        )
        painter.restore()

    # MARK: - Windows integration

    def _exclude_from_screen_capture(self) -> None:
        if self.has_applied_capture_exclusion or sys.platform != "win32":
            return
        window_handle = int(self.winId())
        succeeded = ctypes.windll.user32.SetWindowDisplayAffinity(
            window_handle, WINDOWS_DISPLAY_AFFINITY_EXCLUDE_FROM_CAPTURE
        )
        if succeeded:
            self.has_applied_capture_exclusion = True
        else:
            logger.warning("SetWindowDisplayAffinity failed; the buddy may appear in screenshots")
