"""
Cards near the system tray for what Spooky wants to do or is doing: a permission
question, a background job's progress, the result. They stack upwards, never take the
keyboard from the app the user is in, and are kept out of screenshots, so Claude can't
read them or be told by a page to press them.
"""

from typing import Callable

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from spooky.ui.window_layering import exclude_from_screen_capture

CARD_WIDTH = 340
SCREEN_EDGE_MARGIN = 16
GAP_BETWEEN_CARDS = 8
CORNER_RADIUS = 14
BACKGROUND_COLOR = QColor(24, 24, 27)
BORDER_COLOR = QColor(63, 63, 70)
CARD_STYLE_SHEET = """
QLabel { color: #E4E4E7; font-family: 'Segoe UI'; font-size: 12px; }
QLabel#cardTitle { color: #FFFFFF; font-size: 14px; font-weight: 600; }
QPushButton { color: #FFFFFF; background: #27272A; border: 1px solid #3F3F46; border-radius: 8px;
              padding: 6px 12px; font-family: 'Segoe UI'; font-size: 12px; }
QPushButton:hover { background: #3F3F46; }
QPushButton#primaryButton { background: #3380FF; border: none; font-weight: 600; }
QPushButton#primaryButton:hover { background: #4D90FF; }
"""


class ActionCard(QWidget):
    def __init__(self, card_stack: "ActionCardStack") -> None:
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
        self.card_stack = card_stack
        self.has_applied_capture_exclusion = False

        self.title_label = QLabel()
        self.title_label.setObjectName("cardTitle")
        self.title_label.setWordWrap(True)
        # Plain text: titles and tasks come from Claude, which may have read them off a web page.
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.body_label = QLabel()
        self.body_label.setWordWrap(True)
        self.body_label.setTextFormat(Qt.TextFormat.PlainText)
        self.button_row = QHBoxLayout()
        card_layout = QVBoxLayout(self)
        card_layout.setContentsMargins(16, 12, 16, 12)
        card_layout.setSpacing(8)
        card_layout.addWidget(self.title_label)
        card_layout.addWidget(self.body_label)
        card_layout.addLayout(self.button_row)

    def set_contents(self, title: str, body: str, buttons: list[tuple[str, Callable[[], None]]]) -> None:
        """The first button is the main one."""
        self.title_label.setText(title)
        self.body_label.setText(body)
        self.body_label.setVisible(bool(body))
        while self.button_row.count():
            button_item = self.button_row.takeAt(0)
            if button_item.widget() is not None:
                button_item.widget().deleteLater()
        self.button_row.addStretch(1)
        for button_index, (button_text, on_clicked) in enumerate(buttons):
            button = QPushButton(button_text)
            button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            if button_index == 0:
                button.setObjectName("primaryButton")
            button.clicked.connect(lambda checked=False, chosen=on_clicked: chosen())
            self.button_row.addWidget(button)
        self.adjustSize()
        self.card_stack.show_card(self)
        if not self.has_applied_capture_exclusion:
            self.has_applied_capture_exclusion = exclude_from_screen_capture(self)

    def dismiss(self) -> None:
        self.card_stack.remove_card(self)

    def paintEvent(self, paint_event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(BORDER_COLOR)
        painter.setBrush(BACKGROUND_COLOR)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), CORNER_RADIUS, CORNER_RADIUS)
        painter.end()


class ActionCardStack:
    def __init__(self, top_layer_keeper, height_to_keep_clear: Callable[[], int]) -> None:
        self.top_layer_keeper = top_layer_keeper
        # The tour's card sits in the same corner while it's up.
        self.height_to_keep_clear = height_to_keep_clear
        self.cards: list[ActionCard] = []

    def show_card(self, card: ActionCard) -> None:
        if card not in self.cards:
            self.cards.append(card)
            if self.top_layer_keeper is not None:
                self.top_layer_keeper.keep_on_top(card)
        self.place_cards()
        card.show()

    def remove_card(self, card: ActionCard) -> None:
        if card in self.cards:
            self.cards.remove(card)
        card.hide()
        card.deleteLater()
        self.place_cards()

    def place_cards(self) -> None:
        available_area = QGuiApplication.primaryScreen().availableGeometry()
        next_bottom = available_area.bottom() - SCREEN_EDGE_MARGIN - self.height_to_keep_clear()
        for card in self.cards:
            card.move(available_area.right() - card.width() - SCREEN_EDGE_MARGIN, next_bottom - card.height())
            next_bottom -= card.height() + GAP_BETWEEN_CARDS
