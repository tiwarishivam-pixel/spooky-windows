"""
Captions at the bottom of the screen while Spooky talks (HeyClicky's "Captions
while it talks"). They follow the voice word by word, using the same ElevenLabs
timings the drawings are synced to.

Click-through, never takes focus, kept out of screenshots and above the taskbar
like the other overlays. It only repaints while it is showing.
"""

import re
import time
from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget

from spooky.ui.window_layering import exclude_from_screen_capture
from spooky.voice.elevenlabs_tts_client import SpeechTiming

CHARACTERS_PER_LINE = 64
LINES_PER_PAGE = 2
FRAME_INTERVAL_MILLISECONDS = 50
BOTTOM_MARGIN = 56
HORIZONTAL_PADDING = 20
VERTICAL_PADDING = 12
LINE_HEIGHT = 25
FONT_PIXEL_SIZE = 17
# Long enough to finish reading the last line after the voice stops.
LINGER_AFTER_SPEECH_SECONDS = 1.2
BACKGROUND_COLOR = QColor(18, 18, 22, 225)
SPOKEN_TEXT_COLOR = QColor("#FFFFFF")
UPCOMING_TEXT_COLOR = QColor(255, 255, 255, 120)


@dataclass(frozen=True)
class CaptionLine:
    start_offset: int
    text: str


def split_into_caption_pages(text: str) -> list[list[CaptionLine]]:
    """Whole words only. Each line remembers where it starts in the text, so it can follow the voice."""
    lines: list[CaptionLine] = []
    line_start: int | None = None
    line_end = 0
    for word_match in re.finditer(r"\S+", text):
        if line_start is not None and word_match.end() - line_start > CHARACTERS_PER_LINE:
            lines.append(CaptionLine(line_start, text[line_start:line_end]))
            line_start = None
        if line_start is None:
            line_start = word_match.start()
        line_end = word_match.end()
    if line_start is not None:
        lines.append(CaptionLine(line_start, text[line_start:line_end]))
    return [lines[index : index + LINES_PER_PAGE] for index in range(0, len(lines), LINES_PER_PAGE)]


def page_at_offset(pages: list[list[CaptionLine]], character_offset: int) -> list[CaptionLine]:
    """The last page that has started by this point in the speech."""
    current_page = pages[0]
    for page in pages:
        if page[0].start_offset <= character_offset:
            current_page = page
    return current_page


def spoken_length_of_line(line: CaptionLine, character_offset: int) -> int:
    """How much of the line has been said, rounded up to the end of the word being said."""
    spoken_length = character_offset - line.start_offset
    if spoken_length <= 0:
        return 0
    if spoken_length >= len(line.text):
        return len(line.text)
    next_space = line.text.find(" ", spoken_length)
    return len(line.text) if next_space == -1 else next_space


class CaptionsWindow(QWidget):
    def __init__(self, is_speech_playing) -> None:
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
        self.is_speech_playing = is_speech_playing
        self.pages: list[list[CaptionLine]] = []
        self.speech_timing: SpeechTiming | None = None
        self.current_page: list[CaptionLine] = []
        self.character_offset = 0
        self.quiet_since_time: float | None = None
        self.has_applied_capture_exclusion = False
        self.text_font = QFont("Segoe UI")
        self.text_font.setPixelSize(FONT_PIXEL_SIZE)
        self.text_font.setWeight(QFont.Weight.Medium)
        self.frame_timer = QTimer(self)
        self.frame_timer.setInterval(FRAME_INTERVAL_MILLISECONDS)
        self.frame_timer.timeout.connect(self._advance_frame)

    def show_piece(self, text: str, speech_timing: SpeechTiming) -> None:
        """A piece of the answer has just started playing."""
        pages = split_into_caption_pages(text)
        if not pages:
            return
        self.pages = pages
        self.speech_timing = speech_timing
        self.quiet_since_time = None
        self.current_page = []
        self.frame_timer.start()
        self._advance_frame()
        self.show()
        if not self.has_applied_capture_exclusion:
            self.has_applied_capture_exclusion = exclude_from_screen_capture(self)

    def clear(self) -> None:
        self.frame_timer.stop()
        self.pages = []
        self.speech_timing = None
        self.hide()

    def _advance_frame(self) -> None:
        current_time = time.monotonic()
        if self.is_speech_playing():
            self.quiet_since_time = None
        elif self.quiet_since_time is None:
            self.quiet_since_time = current_time
        elif current_time - self.quiet_since_time >= LINGER_AFTER_SPEECH_SECONDS:
            self.clear()
            return

        self.character_offset = self.speech_timing.character_offset_at(current_time)
        page = page_at_offset(self.pages, self.character_offset)
        if page is not self.current_page:
            self.current_page = page
            self._fit_to_page()
        self.update()

    def _fit_to_page(self) -> None:
        font_metrics = QFontMetricsF(self.text_font)
        widest_line = max(font_metrics.horizontalAdvance(line.text) for line in self.current_page)
        self.setFixedSize(int(widest_line) + HORIZONTAL_PADDING * 2 + 2, LINE_HEIGHT * len(self.current_page) + VERTICAL_PADDING * 2)
        target_screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        available_area = target_screen.availableGeometry()
        self.move(available_area.center().x() - self.width() // 2, available_area.bottom() - self.height() - BOTTOM_MARGIN)

    def paintEvent(self, paint_event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(BACKGROUND_COLOR)
        painter.drawRoundedRect(QRectF(self.rect()), 12, 12)
        painter.setFont(self.text_font)
        font_metrics = QFontMetricsF(self.text_font)
        for line_index, line in enumerate(self.current_page):
            line_width = font_metrics.horizontalAdvance(line.text)
            line_left = (self.width() - line_width) / 2
            line_top = VERTICAL_PADDING + line_index * LINE_HEIGHT
            spoken_length = spoken_length_of_line(line, self.character_offset)
            spoken_text = line.text[:spoken_length]
            line_area = QRectF(line_left, line_top, line_width + 2, LINE_HEIGHT)
            text_flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            painter.setPen(SPOKEN_TEXT_COLOR)
            painter.drawText(line_area, text_flags, spoken_text)
            painter.setPen(UPCOMING_TEXT_COLOR)
            painter.drawText(
                line_area.adjusted(font_metrics.horizontalAdvance(spoken_text), 0, 0, 0), text_flags, line.text[spoken_length:]
            )
        painter.end()
