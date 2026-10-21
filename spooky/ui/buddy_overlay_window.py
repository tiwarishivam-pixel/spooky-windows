"""
Spooky the cat: the buddy that follows the mouse, blinks, shows a waveform
while you talk, a spinner while Claude thinks, and flies over to point at things.
Port of OverlayWindow.swift (BlueCursorView + OverlayWindowManager); the
original's blue triangle is replaced by the cat face in cat_face.py.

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
from PySide6.QtGui import QCursor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QWidget

from spooky.ui.cat_face import paint_cat_face
from spooky.ui.design_system import (
    BUBBLE_TEXT_COLOR,
    BUDDY_CAT_FACE_SIZE,
    BUDDY_MAXIMUM_FLIGHT_LEAN_DEGREES,
    BUDDY_OFFSET_FROM_MOUSE_X,
    BUDDY_OFFSET_FROM_MOUSE_Y,
    BUDDY_POINTING_TILT_DEGREES,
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

# One blink closes and reopens the eyes in this long. Blinks come at a random
# gap so they feel alive rather than mechanical, sometimes as a quick double blink.
BLINK_DURATION_SECONDS = 0.18
SHORTEST_GAP_BETWEEN_BLINKS_SECONDS = 2.5
LONGEST_GAP_BETWEEN_BLINKS_SECONDS = 5.5
DOUBLE_BLINK_CHANCE = 0.2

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
        self.cat_tilt_degrees = 0.0
        self.buddy_flight_scale = 1.0

        self.current_blink_start_time = -1.0
        self.next_blink_start_time = time.monotonic() + SHORTEST_GAP_BETWEEN_BLINKS_SECONDS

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

    def show_onboarding_prompt(self, prompt_text: str) -> None:
        """Types a hint like "press ctrl + alt and introduce yourself" and keeps it up for 10 s."""
        if self.navigation_mode == BuddyNavigationMode.FOLLOWING_CURSOR:
            self._show_bubble_sequence(prompt_text, hold_seconds=10.0, on_finished=None)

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
        # Sit beside the element rather than on top of it: 8 px right, 12 px down.
        offset_target_position = QPointF(target_global_position.x() + 8, target_global_position.y() + 12)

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
            self.buddy_position = self._mouse_following_position()

        self._schedule_blinks()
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

    # MARK: - Blinking

    def _schedule_blinks(self) -> None:
        current_time = time.monotonic()
        if current_time < self.next_blink_start_time:
            return
        self.current_blink_start_time = current_time
        if random.random() < DOUBLE_BLINK_CHANCE:
            self.next_blink_start_time = current_time + BLINK_DURATION_SECONDS + 0.1
        else:
            self.next_blink_start_time = current_time + random.uniform(
                SHORTEST_GAP_BETWEEN_BLINKS_SECONDS, LONGEST_GAP_BETWEEN_BLINKS_SECONDS
            )

    def _current_eye_openness(self) -> float:
        seconds_into_blink = time.monotonic() - self.current_blink_start_time
        if 0.0 <= seconds_into_blink < BLINK_DURATION_SECONDS:
            # Goes 1 -> 0 -> 1 over the blink: the eyes close, then open again.
            return abs(math.cos(math.pi * seconds_into_blink / BLINK_DURATION_SECONDS))
        return 1.0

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

        # Lean into the direction of travel: tangent B'(t) = 2(1-t)(P1-P0) + 2t(P2-P1).
        # A face turned all the way round would end up upside down, so the cat
        # only leans by the horizontal share of the movement.
        tangent_x = 2 * one_minus_t * (control.x() - start.x()) + 2 * eased_progress * (end.x() - control.x())
        tangent_y = 2 * one_minus_t * (control.y() - start.y()) + 2 * eased_progress * (end.y() - control.y())
        tangent_length = math.hypot(tangent_x, tangent_y)
        if tangent_length > 0:
            self.cat_tilt_degrees = BUDDY_MAXIMUM_FLIGHT_LEAN_DEGREES * tangent_x / tangent_length

        # Grow to about 1.3x at the top of the arc, back to 1x on landing.
        self.buddy_flight_scale = 1.0 + math.sin(linear_progress * math.pi) * 0.3

    def _start_pointing_at_element(self, phrase_to_show: str) -> None:
        self.navigation_mode = BuddyNavigationMode.POINTING_AT_TARGET
        self.cat_tilt_degrees = BUDDY_POINTING_TILT_DEGREES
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
        self.cat_tilt_degrees = 0.0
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
            self._paint_cat(painter)

        if self.bubble_text and self.bubble_opacity > 0:
            self._paint_speech_bubble(painter)

        painter.end()

    def _paint_cat(self, painter: QPainter) -> None:
        painter.save()
        painter.translate(BUDDY_ANCHOR_IN_WINDOW)
        painter.rotate(self.cat_tilt_degrees)
        painter.scale(self.buddy_flight_scale, self.buddy_flight_scale)
        paint_cat_face(painter, QPointF(0, 0), BUDDY_CAT_FACE_SIZE, eye_openness=self._current_eye_openness())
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

        # Starts just past the cat's right ear so the bubble never covers its face.
        bubble_left = BUDDY_ANCHOR_IN_WINDOW.x() + BUDDY_CAT_FACE_SIZE * 0.6
        bubble_top = BUDDY_ANCHOR_IN_WINDOW.y() - bubble_height - 6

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
