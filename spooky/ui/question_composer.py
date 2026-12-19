"""
Double Ctrl opens a small text box near the cursor. Typed questions follow
the same screen-aware response pipeline as spoken questions.

Unlike the overlays this window has to take the keyboard, and it hands it back
to the app the user was in when it closes. It is kept out of screenshots.
"""

from PySide6.QtCore import QEvent, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QWidget

from spooky.ui.design_system import OVERLAY_CURSOR_BLUE
from spooky.ui.window_layering import (
    exclude_from_screen_capture,
    foreground_window_handle,
    give_foreground_to,
    take_foreground,
)

COMPOSER_WIDTH = 460
COMPOSER_HEIGHT = 46
OFFSET_FROM_CURSOR = 16
SCREEN_EDGE_MARGIN = 12
CORNER_RADIUS = 12
BACKGROUND_COLOR = QColor(18, 18, 22)
COMPOSER_STYLE = """
QLineEdit {
    background: transparent;
    border: none;
    color: white;
    font-family: "Segoe UI";
    font-size: 15px;
    selection-background-color: #3380FF;
}
"""


def composer_position(
    cursor_x: int, cursor_y: int, available_left: int, available_top: int, available_right: int, available_bottom: int
) -> tuple[int, int]:
    """Just below and to the right of the cursor, flipped or pushed back to stay on the screen."""
    x = min(cursor_x + OFFSET_FROM_CURSOR, available_right - COMPOSER_WIDTH - SCREEN_EDGE_MARGIN)
    y = cursor_y + OFFSET_FROM_CURSOR
    if y + COMPOSER_HEIGHT + SCREEN_EDGE_MARGIN > available_bottom:
        y = cursor_y - OFFSET_FROM_CURSOR - COMPOSER_HEIGHT
    return max(x, available_left + SCREEN_EDGE_MARGIN), max(y, available_top + SCREEN_EDGE_MARGIN)


class FollowUpBar(QWidget):
    """A short-lived row of editable questions. Never steal focus or submit a turn."""

    chose_question = Signal(str)

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet("""
            QPushButton {
                color: #f2f7ff; background: #191d27; border: 1px solid #475677;
                font: 13px "Segoe UI"; border-radius: 16px; padding: 0 13px;
            }
            QPushButton:hover { background: #25477b; border-color: #80b3ff; }
            QPushButton:pressed { background: #163157; }
            QPushButton#dismiss { padding: 0; font-size: 18px; color: #c5d3ef; }
        """)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.questions: tuple[str, ...] = ()
        self.buttons = [QPushButton(), QPushButton()]
        for index, button in enumerate(self.buttons):
            button.clicked.connect(lambda checked=False, index=index: self.choose(index))
            layout.addWidget(button)
        dismiss_button = QPushButton("×")
        dismiss_button.setObjectName("dismiss")
        dismiss_button.setAccessibleName("Dismiss follow-up questions")
        dismiss_button.setFixedWidth(32)
        dismiss_button.clicked.connect(self.dismiss)
        layout.addWidget(dismiss_button)
        for button in [*self.buttons, dismiss_button]:
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFixedHeight(32)
        self.expiry = QTimer(self)
        self.expiry.setSingleShot(True)
        self.expiry.timeout.connect(self.dismiss)

    def offer(self, questions: tuple[str, ...]) -> None:
        self.dismiss()
        self.questions = questions[:2]
        if not self.questions:
            return
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        available = screen.availableGeometry()
        max_width = min(390, (available.width() - 72) // len(self.questions))
        for button, question in zip(self.buttons, self.questions):
            button.ensurePolished()
            label = button.fontMetrics().elidedText(question, Qt.TextElideMode.ElideRight, max_width - 32)
            button.setText(label.replace("&", "&&"))
            button.setAccessibleName(question)
            button.setToolTip(f"Edit before asking · {question}")
            button.setFixedWidth(min(max_width, button.fontMetrics().horizontalAdvance(label) + 32))
            button.show()
        self.adjustSize()
        # Leave room for the hands-free status pill.
        self.move(available.center().x() - self.width() // 2, available.top() + 44)
        self.show()
        exclude_from_screen_capture(self)
        self.expiry.start(15000)

    def choose(self, index: int) -> None:
        if index < len(self.questions):
            question = self.questions[index]
            self.dismiss()
            self.chose_question.emit(question)

    def dismiss(self) -> None:
        self.expiry.stop()
        self.hide()
        self.questions = ()
        for button in self.buttons:
            button.hide()
            button.setText("")
            button.setToolTip("")
            button.setAccessibleName("")


class QuestionComposer(QWidget):
    question_submitted = Signal(str)

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(COMPOSER_STYLE)
        self.setFixedSize(COMPOSER_WIDTH, COMPOSER_HEIGHT)
        self.previous_foreground_window = 0
        self.has_been_active = False
        self.has_applied_capture_exclusion = False

        self.text_box = QLineEdit(self)
        self.follow_ups = FollowUpBar()
        self.follow_ups.chose_question.connect(self._edit_question)
        self.follow_ups.expiry.timeout.connect(lambda: self.text_box.setPlaceholderText("Ask Spooky about your screen…"))
        self.text_box.textEdited.connect(lambda text: self.follow_ups.dismiss() if text else None)
        self.text_box.setPlaceholderText("Ask Spooky about your screen…")
        self.text_box.returnPressed.connect(self._submit)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 14, 0)
        layout.addWidget(self.text_box)

    def _edit_question(self, question: str) -> None:
        self.show_near_cursor()
        self.text_box.setText(question)
        self.text_box.setFocus()

    def show_near_cursor(self) -> None:
        if self.isVisible():
            take_foreground(self)
            return
        cursor_position = QCursor.pos()
        target_screen = QGuiApplication.screenAt(cursor_position) or QGuiApplication.primaryScreen()
        available_area = target_screen.availableGeometry()
        self.move(
            *composer_position(
                cursor_position.x(),
                cursor_position.y(),
                available_area.left(),
                available_area.top(),
                available_area.right(),
                available_area.bottom(),
            )
        )
        self.previous_foreground_window = foreground_window_handle()
        self.has_been_active = False
        self.text_box.clear()
        self.text_box.setPlaceholderText(
            "Ask Spooky or press ↑ / ↓ to edit a suggestion." if self.follow_ups.questions
            else "Ask Spooky about your screen…"
        )
        self.show()
        if not self.has_applied_capture_exclusion:
            self.has_applied_capture_exclusion = exclude_from_screen_capture(self)
        take_foreground(self)
        self.text_box.setFocus()

    def close_and_return_to_previous_app(self) -> None:
        self.follow_ups.dismiss()
        self.hide()
        if self.previous_foreground_window:
            give_foreground_to(self.previous_foreground_window)
            self.previous_foreground_window = 0

    def _submit(self) -> None:
        question_text = self.text_box.text().strip()
        self.close_and_return_to_previous_app()
        if question_text:
            self.question_submitted.emit(question_text)

    def paintEvent(self, paint_event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(OVERLAY_CURSOR_BLUE, 1.5))
        painter.setBrush(BACKGROUND_COLOR)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), CORNER_RADIUS, CORNER_RADIUS)
        painter.end()

    def keyPressEvent(self, key_event) -> None:
        if self.follow_ups.questions and not self.text_box.text() and key_event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.follow_ups.choose(0 if key_event.key() == Qt.Key.Key_Up else len(self.follow_ups.questions) - 1)
            return
        if key_event.key() == Qt.Key.Key_Escape:
            self.close_and_return_to_previous_app()
            return
        super().keyPressEvent(key_event)

    def changeEvent(self, change_event) -> None:
        if change_event.type() == QEvent.Type.ActivationChange and self.isVisible():
            if self.isActiveWindow():
                self.has_been_active = True
            elif self.has_been_active:
                # The user clicked somewhere else, so that app already has the keyboard.
                self.previous_foreground_window = 0
                self.hide()
        super().changeEvent(change_event)
