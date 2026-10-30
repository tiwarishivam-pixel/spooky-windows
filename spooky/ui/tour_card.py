"""
The small card near the system tray during the first-run tour: which step, what to
try, and Next and Skip buttons. It never takes the keyboard from the app the user is
trying things in, and it is kept out of screenshots, so Claude never talks about it.
"""

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from spooky.ui.window_layering import exclude_from_screen_capture

CARD_WIDTH = 320
SCREEN_EDGE_MARGIN = 16
CORNER_RADIUS = 14
BACKGROUND_COLOR = QColor(24, 24, 27)
BORDER_COLOR = QColor(63, 63, 70)
CARD_STYLE_SHEET = """
QLabel { color: #FFFFFF; font-family: 'Segoe UI'; font-size: 14px; }
QLabel#stepCounter { color: #A1A1AA; font-size: 11px; font-weight: 600; }
QPushButton { color: #FFFFFF; background: #3380FF; border: none; border-radius: 8px;
              padding: 6px 14px; font-family: 'Segoe UI'; font-size: 12px; font-weight: 600; }
QPushButton:hover { background: #4D90FF; }
QPushButton#skipButton { background: transparent; color: #A1A1AA; font-weight: 400; padding: 6px 4px; }
QPushButton#skipButton:hover { color: #FFFFFF; }
"""


class TourCard(QWidget):
    next_clicked = Signal()
    skip_clicked = Signal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet(CARD_STYLE_SHEET)
        self.setFixedWidth(CARD_WIDTH)
        self.has_applied_capture_exclusion = False

        self.step_counter_label = QLabel()
        self.step_counter_label.setObjectName("stepCounter")
        self.instruction_label = QLabel()
        self.instruction_label.setWordWrap(True)
        next_button = QPushButton("Next")
        next_button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        next_button.clicked.connect(self.next_clicked)
        skip_button = QPushButton("Skip tour")
        skip_button.setObjectName("skipButton")
        skip_button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        skip_button.clicked.connect(self.skip_clicked)

        button_row = QHBoxLayout()
        button_row.addWidget(skip_button)
        button_row.addStretch(1)
        button_row.addWidget(next_button)
        card_layout = QVBoxLayout(self)
        card_layout.setContentsMargins(18, 14, 18, 14)
        card_layout.setSpacing(8)
        card_layout.addWidget(self.step_counter_label)
        card_layout.addWidget(self.instruction_label)
        card_layout.addLayout(button_row)

    def show_step(self, step_number: int, step_count: int, instruction_text: str) -> None:
        self.step_counter_label.setText(f"TOUR  {step_number} OF {step_count}")
        self.instruction_label.setText(instruction_text)
        self.adjustSize()
        # Near the tray, where the settings are, and away from what the user is trying things on.
        available_area = QGuiApplication.primaryScreen().availableGeometry()
        self.move(
            available_area.right() - self.width() - SCREEN_EDGE_MARGIN,
            available_area.bottom() - self.height() - SCREEN_EDGE_MARGIN,
        )
        self.show()
        if not self.has_applied_capture_exclusion:
            self.has_applied_capture_exclusion = exclude_from_screen_capture(self)

    def paintEvent(self, paint_event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(BORDER_COLOR)
        painter.setBrush(BACKGROUND_COLOR)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), CORNER_RADIUS, CORNER_RADIUS)
        painter.end()
