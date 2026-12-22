"""
A small status pill at the top centre of the screen while hands-free mode is
on: Say "hey spooky", Listening, Thinking or Speaking (and "Getting ready…"
while the offline wake model downloads or loads).

Click-through, never takes focus, kept out of screenshots (so Claude never
sees it) and above the taskbar like the buddy. It only repaints while it is
animating.
"""

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget

from spooky.ui.buddy_overlay_window import CompanionVoiceState
from spooky.ui.design_system import OVERLAY_CURSOR_BLUE
from spooky.ui.window_layering import exclude_from_screen_capture

FRAME_INTERVAL_MILLISECONDS = 33
PILL_HEIGHT = 30
PILL_TOP_MARGIN = 6
INDICATOR_AREA_WIDTH = 30
TEXT_RIGHT_PADDING = 14
FADE_SECONDS = 0.25
PILL_BACKGROUND_COLOR = QColor(18, 18, 22, 230)
PILL_BORDER_COLOR = QColor(255, 255, 255, 34)
PILL_TEXT_COLOR = QColor("#FFFFFF")
# Shown for a moment when hands-free mode is switched off, then the pill fades away.
TURNED_OFF_TEXT = "Hands-free off"
TURNED_OFF_HOLD_SECONDS = 1.2

GETTING_READY_TEXT = "Getting ready…"

STATUS_TEXT_BY_VOICE_STATE = {
    CompanionVoiceState.IDLE: 'Say "hey spooky"',
    CompanionVoiceState.LISTENING: "Listening",
    CompanionVoiceState.PROCESSING: "Thinking",
    CompanionVoiceState.RESPONDING: "Speaking",
}


class VoiceStatusPill(QWidget):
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
        self.status_text = STATUS_TEXT_BY_VOICE_STATE[CompanionVoiceState.IDLE]
        self.voice_state = CompanionVoiceState.IDLE
        self.audio_power_level = 0.0
        self.is_turned_off = False
        self.is_guiding = False
        self.guidance_instruction = ""
        self.is_wake_word_ready = True
        self.fade_start_time = 0.0
        self.is_fading_in = True
        self.has_applied_capture_exclusion = False
        self.text_font = QFont("Segoe UI")
        self.text_font.setPixelSize(12)
        self.text_font.setWeight(QFont.Weight.DemiBold)
        self.frame_timer = QTimer(self)
        self.frame_timer.setInterval(FRAME_INTERVAL_MILLISECONDS)
        self.frame_timer.timeout.connect(self._advance_frame)
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self._start_fading_out)

    # MARK: Public API

    def set_guidance_instruction(self, instruction: str) -> None:
        self.guidance_instruction = " ".join(instruction.split())
        if self.is_guiding:
            self.set_voice_state(self.voice_state)

    def set_guidance_active(
        self, is_guiding: bool, hands_free_enabled: bool, voice_state: CompanionVoiceState
    ) -> None:
        self.is_guiding = is_guiding
        if is_guiding or hands_free_enabled:
            self.show_hands_free_on(voice_state, self.is_wake_word_ready)
        else:
            self.hide_timer.stop()
            self.frame_timer.stop()
            self.hide()

    def show_hands_free_on(self, voice_state: CompanionVoiceState, is_wake_word_ready: bool) -> None:
        self.hide_timer.stop()
        self.is_turned_off = False
        self.is_wake_word_ready = is_wake_word_ready
        self.set_voice_state(voice_state)
        if not self.isVisible() or not self.is_fading_in:
            self.is_fading_in = True
            self.fade_start_time = time.monotonic()
        self._place_on_cursor_screen()
        self.show()
        if not self.has_applied_capture_exclusion:
            self.has_applied_capture_exclusion = exclude_from_screen_capture(self)
        self.frame_timer.start()

    def show_hands_free_off(self) -> None:
        if self.is_guiding or not self.isVisible():
            return
        self.is_turned_off = True
        self._set_text(TURNED_OFF_TEXT)
        self.hide_timer.start(int(TURNED_OFF_HOLD_SECONDS * 1000))
        self.frame_timer.start()

    def set_voice_state(self, voice_state: CompanionVoiceState) -> None:
        if self.is_turned_off:
            return
        self.voice_state = voice_state
        if self.is_guiding:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            max_width = min(540, max(80, screen.availableGeometry().width() - 190))
            direction = QFontMetricsF(self.text_font).elidedText(
                self.guidance_instruction or "Guiding", Qt.TextElideMode.ElideRight, max_width
            )
            self._set_text(f"{direction}  ·  Esc to pause")
            self.frame_timer.start()
            return
        is_waiting_for_the_model = voice_state == CompanionVoiceState.IDLE and not self.is_wake_word_ready
        self._set_text(GETTING_READY_TEXT if is_waiting_for_the_model else STATUS_TEXT_BY_VOICE_STATE[voice_state])
        self.frame_timer.start()

    def set_wake_word_ready(self, is_wake_word_ready: bool) -> None:
        self.is_wake_word_ready = is_wake_word_ready
        self.set_voice_state(self.voice_state)

    def set_audio_power_level(self, audio_power_level: float) -> None:
        self.audio_power_level = audio_power_level

    # MARK: Layout and frames

    def _set_text(self, status_text: str) -> None:
        self.status_text = status_text
        text_width = QFontMetricsF(self.text_font).horizontalAdvance(status_text)
        self.setFixedSize(int(INDICATOR_AREA_WIDTH + text_width + TEXT_RIGHT_PADDING), PILL_HEIGHT)
        if self.isVisible():
            self._place_on_cursor_screen()
        self.update()

    def _place_on_cursor_screen(self) -> None:
        target_screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        available_area = target_screen.availableGeometry()
        self.move(available_area.center().x() - self.width() // 2, available_area.top() + PILL_TOP_MARGIN)

    def _start_fading_out(self) -> None:
        self.is_fading_in = False
        self.fade_start_time = time.monotonic()
        self.frame_timer.start()

    def _opacity(self) -> float:
        fade_progress = min(1.0, (time.monotonic() - self.fade_start_time) / FADE_SECONDS)
        return fade_progress if self.is_fading_in else 1.0 - fade_progress

    def _advance_frame(self) -> None:
        if not self.is_fading_in and self._opacity() <= 0.0:
            self.frame_timer.stop()
            self.hide()
            return
        is_animating = self.voice_state != CompanionVoiceState.IDLE or self._opacity() < 1.0
        if not is_animating and not self.is_turned_off:
            # Nothing moves in "Always on": stop repainting until the state changes.
            self.frame_timer.stop()
        self.update()

    # MARK: Painting

    def paintEvent(self, paint_event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(self._opacity())
        pill_area = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        painter.setPen(PILL_BORDER_COLOR)
        painter.setBrush(PILL_BACKGROUND_COLOR)
        painter.drawRoundedRect(pill_area, pill_area.height() / 2, pill_area.height() / 2)

        indicator_center = QPointF(INDICATOR_AREA_WIDTH / 2 + 2, self.height() / 2)
        if self.is_turned_off:
            self._paint_dot(painter, indicator_center, 3.5, QColor(150, 150, 150))
        elif self.voice_state == CompanionVoiceState.LISTENING:
            # A dot with a halo that grows with the user's voice.
            halo_radius = 4.0 + min(1.0, self.audio_power_level * 12) * 5.0
            halo_color = QColor(OVERLAY_CURSOR_BLUE)
            halo_color.setAlpha(90)
            self._paint_dot(painter, indicator_center, halo_radius, halo_color)
            self._paint_dot(painter, indicator_center, 3.5, OVERLAY_CURSOR_BLUE)
        elif self.voice_state == CompanionVoiceState.PROCESSING:
            # Three dots taking turns, like someone thinking.
            for dot_index in range(3):
                phase = time.monotonic() * 6 - dot_index * 0.9
                dot_opacity = 0.35 + 0.65 * max(0.0, math.sin(phase))
                dot_color = QColor(OVERLAY_CURSOR_BLUE)
                dot_color.setAlphaF(dot_opacity)
                self._paint_dot(painter, indicator_center + QPointF((dot_index - 1) * 6, 0), 2.2, dot_color)
        elif self.voice_state == CompanionVoiceState.RESPONDING:
            # Three little bars bouncing, like a voice.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(OVERLAY_CURSOR_BLUE)
            for bar_index in range(3):
                bar_height = 4 + 8 * abs(math.sin(time.monotonic() * 7 + bar_index * 1.3))
                bar_area = QRectF(indicator_center.x() - 6 + bar_index * 5 - 1.25, indicator_center.y() - bar_height / 2, 2.5, bar_height)
                painter.drawRoundedRect(bar_area, 1.25, 1.25)
        else:
            self._paint_dot(painter, indicator_center, 3.5, OVERLAY_CURSOR_BLUE)

        painter.setFont(self.text_font)
        painter.setPen(PILL_TEXT_COLOR)
        text_area = QRectF(INDICATOR_AREA_WIDTH, 0, self.width() - INDICATOR_AREA_WIDTH - TEXT_RIGHT_PADDING + 4, self.height())
        painter.drawText(text_area, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.status_text)
        painter.end()

    @staticmethod
    def _paint_dot(painter: QPainter, center: QPointF, radius: float, color: QColor) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(center, radius, radius)
