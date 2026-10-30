"""
The floating control panel that opens from the tray icon. Port of
CompanionPanelView.swift + MenuBarPanelManager.swift.

Sections (same order as the macOS panel):
  header        "Spooky", live status, close button
  copy          first-launch intro / "hold ctrl + alt to talk" / permissions warning
  email + start first launch only (email step only when SPOOKY_EMAIL_SIGNUP_URL is set)
  permissions   microphone (the only permission Windows needs)
  settings      Show Spooky toggle, speech-to-text provider, model picker
  feedback      optional link button (SPOOKY_FEEDBACK_URL)
  footer        Quit Spooky, Watch Onboarding Again

It is a Qt "popup" window, so clicking anywhere outside closes it, like the
click-outside-to-dismiss monitor in the original.
"""

import os
import webbrowser

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from spooky.core.app_configuration import AVAILABLE_CLAUDE_MODELS
from spooky.core.windows_permissions import has_microphone_permission, open_microphone_privacy_settings
from spooky.ui.buddy_overlay_window import CompanionVoiceState

PANEL_WIDTH = 320
PANEL_CORNER_RADIUS = 14
PANEL_BACKGROUND_COLOR = QColor(24, 24, 27)
PERMISSION_POLL_INTERVAL_MILLISECONDS = 1500

PANEL_STYLE_SHEET = """
QLabel { color: #E4E4E7; font-family: 'Segoe UI'; font-size: 12px; }
QLabel#panelTitle { font-size: 15px; font-weight: 600; color: #FFFFFF; }
QLabel#statusText { color: #A1A1AA; font-size: 11px; }
QLabel#sectionHeading { color: #71717A; font-size: 10px; font-weight: 600; letter-spacing: 1px; }
QLabel#mutedText { color: #A1A1AA; font-size: 11px; }
QLabel#warningText { color: #FBBF24; font-weight: 600; }
QLabel#grantedText { color: #4ADE80; font-size: 11px; }
QPushButton { color: #FFFFFF; background: #27272A; border: 1px solid #3F3F46; border-radius: 8px;
              padding: 6px 10px; font-family: 'Segoe UI'; font-size: 12px; }
QPushButton:hover { background: #3F3F46; }
QPushButton#primaryButton { background: #3380FF; border: none; font-weight: 600; }
QPushButton#primaryButton:hover { background: #4D90FF; }
QPushButton#selectedModelButton { background: #3380FF; border: none; }
QPushButton#linkButton { background: transparent; border: none; color: #A1A1AA; padding: 2px; }
QPushButton#linkButton:hover { color: #FFFFFF; }
QPushButton#closeButton { background: transparent; border: none; color: #A1A1AA; font-size: 14px; padding: 0 4px; }
QPushButton#closeButton:hover { color: #FFFFFF; }
QLineEdit { color: #FFFFFF; background: #18181B; border: 1px solid #3F3F46; border-radius: 8px; padding: 6px; }
QCheckBox { color: #E4E4E7; font-family: 'Segoe UI'; font-size: 12px; }
"""

STATUS_TEXT_BY_VOICE_STATE = {
    CompanionVoiceState.IDLE: "Ready",
    CompanionVoiceState.LISTENING: "Listening",
    CompanionVoiceState.PROCESSING: "Thinking",
    CompanionVoiceState.RESPONDING: "Talking",
}


def _make_label(text: str, object_name: str | None = None, word_wrap: bool = True) -> QLabel:
    label = QLabel(text)
    if object_name:
        label.setObjectName(object_name)
    label.setWordWrap(word_wrap)
    return label


def _make_button(text: str, object_name: str | None = None) -> QPushButton:
    button = QPushButton(text)
    if object_name:
        button.setObjectName(object_name)
    # All buttons show a pointer cursor on hover, as in the original's conventions.
    button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
    return button


class CompanionPanelWindow(QWidget):
    def __init__(self, companion_manager, push_to_talk_shortcut_text: str) -> None:
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(PANEL_WIDTH)
        self.setStyleSheet(PANEL_STYLE_SHEET)

        self.companion_manager = companion_manager
        self.push_to_talk_shortcut_text = push_to_talk_shortcut_text
        self.has_microphone_permission = has_microphone_permission()

        self.panel_layout = QVBoxLayout(self)
        self.panel_layout.setContentsMargins(18, 16, 18, 16)
        self.panel_layout.setSpacing(10)

        self.status_label = _make_label("", "statusText", word_wrap=False)
        self._rebuild_contents()

        companion_manager.voice_state_changed.connect(self._update_status_label)
        companion_manager.panel_dismiss_requested.connect(self.hide)

        # Poll the microphone switch while open, so the panel updates live after
        # the user flips it in Windows Settings.
        self.permission_poll_timer = QTimer(self)
        self.permission_poll_timer.setInterval(PERMISSION_POLL_INTERVAL_MILLISECONDS)
        self.permission_poll_timer.timeout.connect(self._refresh_microphone_permission)

    # MARK: - Showing

    def toggle_near(self, anchor_rectangle: QRect | None) -> None:
        if self.isVisible():
            self.hide()
            return
        self.show_near(anchor_rectangle)

    def show_near(self, anchor_rectangle: QRect | None) -> None:
        self._refresh_microphone_permission(force_rebuild=True)
        self.adjustSize()

        # Sit just above the tray icon, inside the screen's usable area (above the taskbar).
        anchor_point = anchor_rectangle.center() if anchor_rectangle and anchor_rectangle.isValid() else QCursor.pos()
        target_screen = QGuiApplication.screenAt(anchor_point) or QGuiApplication.primaryScreen()
        available_area = target_screen.availableGeometry()
        panel_left = min(max(anchor_point.x() - self.width() // 2, available_area.left() + 8), available_area.right() - self.width() - 8)
        panel_top = available_area.bottom() - self.height() - 8
        self.move(panel_left, panel_top)

        self.show()
        self.permission_poll_timer.start()

    def hideEvent(self, hide_event) -> None:
        self.permission_poll_timer.stop()
        super().hideEvent(hide_event)

    def paintEvent(self, paint_event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        background_path = QPainterPath()
        background_path.addRoundedRect(self.rect().adjusted(1, 1, -1, -1), PANEL_CORNER_RADIUS, PANEL_CORNER_RADIUS)
        painter.fillPath(background_path, PANEL_BACKGROUND_COLOR)
        painter.setPen(QColor(63, 63, 70))
        painter.drawPath(background_path)
        painter.end()

    # MARK: - Building the sections

    def _clear_layout(self) -> None:
        while self.panel_layout.count():
            layout_item = self.panel_layout.takeAt(0)
            if layout_item.widget() is not None and layout_item.widget() is not self.status_label:
                layout_item.widget().deleteLater()
            elif layout_item.layout() is not None:
                self._delete_nested_layout(layout_item.layout())
                layout_item.layout().deleteLater()

    def _delete_nested_layout(self, nested_layout) -> None:
        while nested_layout.count():
            layout_item = nested_layout.takeAt(0)
            if layout_item.widget() is not None and layout_item.widget() is not self.status_label:
                layout_item.widget().deleteLater()
            elif layout_item.layout() is not None:
                self._delete_nested_layout(layout_item.layout())
                layout_item.layout().deleteLater()

    def _rebuild_contents(self) -> None:
        self._clear_layout()
        self._add_header()
        self._add_copy_section()
        if not self.companion_manager.has_completed_onboarding:
            self._add_email_and_start_section()
        self._add_permissions_section()
        self._add_settings_section()
        if self.companion_manager.app_configuration.feedback_url:
            self._add_feedback_button()
        self._add_footer()
        self.adjustSize()

    def _add_header(self) -> None:
        header_row = QHBoxLayout()
        header_row.addWidget(_make_label("Spooky", "panelTitle", word_wrap=False))
        header_row.addSpacing(6)
        self._update_status_label(self.companion_manager.voice_state)
        header_row.addWidget(self.status_label)
        header_row.addStretch(1)
        close_button = _make_button("✕", "closeButton")
        close_button.clicked.connect(self.hide)
        header_row.addWidget(close_button)
        self.panel_layout.addLayout(header_row)

    def _add_copy_section(self) -> None:
        if not self.companion_manager.has_completed_onboarding:
            self.panel_layout.addWidget(_make_label("Hi, this is Spooky."))
            self.panel_layout.addWidget(
                _make_label(
                    "An AI buddy that lives next to your cursor. It can see your screen, talk to you, "
                    "and point at stuff while you learn.",
                    "mutedText",
                )
            )
            self.panel_layout.addWidget(
                _make_label(
                    "Nothing runs in the background. Spooky only takes a screenshot while you hold "
                    f"{self.push_to_talk_shortcut_text}.",
                    "mutedText",
                )
            )
        elif not self.has_microphone_permission:
            self.panel_layout.addWidget(_make_label("Permissions needed", "warningText"))
            self.panel_layout.addWidget(
                _make_label("Microphone access was turned off. Grant it below to keep using Spooky.", "mutedText")
            )
        else:
            self.panel_layout.addWidget(_make_label(f"Hold {self.push_to_talk_shortcut_text} to talk."))

    def _add_email_and_start_section(self) -> None:
        needs_email_step = (
            bool(self.companion_manager.app_configuration.email_signup_url)
            and not self.companion_manager.user_preferences.submitted_email
        )
        if needs_email_step:
            self.panel_layout.addWidget(_make_label("Drop your email to get started."))
            self.panel_layout.addWidget(_make_label("If this keeps getting built, you'll stay in the loop.", "mutedText"))
            email_row = QHBoxLayout()
            email_input = QLineEdit()
            email_input.setPlaceholderText("you@example.com")
            submit_button = _make_button("Submit", "primaryButton")

            def submit_email() -> None:
                if email_input.text().strip():
                    self.companion_manager.submit_email(email_input.text())
                    self._rebuild_contents()

            submit_button.clicked.connect(submit_email)
            email_input.returnPressed.connect(submit_email)
            email_row.addWidget(email_input, 1)
            email_row.addWidget(submit_button)
            self.panel_layout.addLayout(email_row)
            return

        self.panel_layout.addWidget(_make_label("You're all set. Hit Start to meet Spooky."))
        start_button = _make_button("Start", "primaryButton")
        start_button.clicked.connect(self.companion_manager.trigger_onboarding)
        start_button.setEnabled(self.has_microphone_permission)
        self.panel_layout.addWidget(start_button)

    def _add_permissions_section(self) -> None:
        self.panel_layout.addSpacing(4)
        self.panel_layout.addWidget(_make_label("PERMISSIONS", "sectionHeading"))

        microphone_row = QHBoxLayout()
        microphone_row.addWidget(_make_label("Microphone", word_wrap=False))
        microphone_row.addStretch(1)
        if self.has_microphone_permission:
            microphone_row.addWidget(_make_label("Granted", "grantedText", word_wrap=False))
        else:
            grant_button = _make_button("Grant")
            grant_button.clicked.connect(open_microphone_privacy_settings)
            microphone_row.addWidget(grant_button)
        self.panel_layout.addLayout(microphone_row)

        screen_row = QHBoxLayout()
        screen_row.addWidget(_make_label("Screen capture", word_wrap=False))
        screen_row.addStretch(1)
        screen_row.addWidget(_make_label("No permission needed", "grantedText", word_wrap=False))
        self.panel_layout.addLayout(screen_row)

    def _add_settings_section(self) -> None:
        self.panel_layout.addSpacing(4)
        self.panel_layout.addWidget(_make_label("SETTINGS", "sectionHeading"))

        show_spooky_checkbox = QCheckBox("Show Spooky")
        show_spooky_checkbox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        show_spooky_checkbox.setChecked(self.companion_manager.is_spooky_cursor_enabled)
        show_spooky_checkbox.toggled.connect(self.companion_manager.set_spooky_cursor_enabled)
        self.panel_layout.addWidget(show_spooky_checkbox)

        hands_free_checkbox = QCheckBox("Hands-free: answers \"hey spooky\" (tap ctrl 3 times)")
        hands_free_checkbox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        hands_free_checkbox.setChecked(self.companion_manager.is_hands_free_enabled)
        hands_free_checkbox.toggled.connect(self.companion_manager.set_hands_free_enabled)
        self.panel_layout.addWidget(hands_free_checkbox)

        captions_checkbox = QCheckBox("Captions while Spooky talks")
        captions_checkbox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        captions_checkbox.setChecked(self.companion_manager.are_captions_enabled)
        captions_checkbox.toggled.connect(self.companion_manager.set_captions_enabled)
        self.panel_layout.addWidget(captions_checkbox)

        self.panel_layout.addWidget(_make_label("Tap ctrl twice to type a question instead.", "mutedText"))

        speech_row = QHBoxLayout()
        speech_row.addWidget(_make_label("Speech to Text", word_wrap=False))
        speech_row.addStretch(1)
        speech_row.addWidget(
            _make_label(self.companion_manager.transcription_provider.display_name, "mutedText", word_wrap=False)
        )
        self.panel_layout.addLayout(speech_row)

        self.panel_layout.addWidget(_make_label("Model", word_wrap=False))
        model_row = QHBoxLayout()
        for model_id, model_display_name in AVAILABLE_CLAUDE_MODELS.items():
            short_model_name = model_display_name.split(" (")[0]
            is_selected_model = model_id == self.companion_manager.selected_claude_model
            model_button = _make_button(short_model_name, "selectedModelButton" if is_selected_model else None)
            model_button.clicked.connect(
                lambda checked=False, chosen_model_id=model_id: self._select_model(chosen_model_id)
            )
            model_row.addWidget(model_button)
        self.panel_layout.addLayout(model_row)
        self._add_memory_row()

    def _add_memory_row(self) -> None:
        memory_row = QHBoxLayout()
        open_memory_button = _make_button("What Spooky remembers", "linkButton")
        open_memory_button.clicked.connect(lambda: os.startfile(self.companion_manager.user_memory.ensure_memory_file_exists()))
        memory_row.addWidget(open_memory_button)
        memory_row.addStretch(1)
        forget_button = _make_button("Forget everything", "linkButton")

        def forget_after_second_click() -> None:
            # Deleting can't be undone, so the first click only asks.
            if forget_button.text() == "Forget everything":
                forget_button.setText("Click again to delete")
                return
            self.companion_manager.forget_everything_remembered()
            forget_button.setText("Forgotten")
            forget_button.setEnabled(False)

        forget_button.clicked.connect(forget_after_second_click)
        memory_row.addWidget(forget_button)
        self.panel_layout.addLayout(memory_row)

    def _select_model(self, model_id: str) -> None:
        self.companion_manager.set_selected_claude_model(model_id)
        self._rebuild_contents()

    def _add_feedback_button(self) -> None:
        feedback_button = _make_button("Got feedback? Bugs, ideas, anything")
        feedback_button.clicked.connect(lambda: webbrowser.open(self.companion_manager.app_configuration.feedback_url))
        self.panel_layout.addWidget(feedback_button)

    def _add_footer(self) -> None:
        footer_row = QHBoxLayout()
        quit_button = _make_button("Quit Spooky", "linkButton")
        quit_button.clicked.connect(QApplication.quit)
        footer_row.addWidget(quit_button)
        footer_row.addStretch(1)
        if self.companion_manager.has_completed_onboarding:
            replay_button = _make_button("Watch Onboarding Again", "linkButton")
            replay_button.clicked.connect(self.companion_manager.replay_onboarding)
            footer_row.addWidget(replay_button)
        self.panel_layout.addLayout(footer_row)

    # MARK: - Live updates

    def _update_status_label(self, voice_state: CompanionVoiceState) -> None:
        if voice_state == CompanionVoiceState.IDLE and self.companion_manager.is_overlay_visible:
            status_text = "Active"
        else:
            status_text = STATUS_TEXT_BY_VOICE_STATE[voice_state]
        self.status_label.setText(f"● {status_text}")

    def _refresh_microphone_permission(self, force_rebuild: bool = False) -> None:
        current_permission = has_microphone_permission()
        permission_changed = current_permission != self.has_microphone_permission
        if permission_changed and current_permission:
            self.companion_manager.analytics.track_permission_granted("microphone")
            self.companion_manager.analytics.track_all_permissions_granted()
        self.has_microphone_permission = current_permission
        if permission_changed or force_rebuild:
            self._rebuild_contents()
