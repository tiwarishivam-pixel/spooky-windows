"""
The floating control panel that opens from the tray icon. Port of
CompanionPanelView.swift + MenuBarPanelManager.swift.

Sections (same order as the macOS panel):
  header        "Spooky", live status, close button
  copy          first-launch intro / "hold ctrl + alt to talk" / permissions warning
  account       proxy mode only: sign in with an emailed code, questions left this
                month, Upgrade to Pro (Stripe Checkout) or Manage plan, Sign out
  email + start first launch only (email step only when SPOOKY_EMAIL_SIGNUP_URL is set,
                and never in proxy mode, where signing in already asks for the email)
  permissions   microphone (the only permission Windows needs)
  settings      Show Spooky toggle, speech-to-text provider, model picker
  support       optional email button (SPOOKY_SUPPORT_EMAIL)
  feedback      optional link button (SPOOKY_FEEDBACK_URL)
  footer        Quit Spooky, Watch Onboarding Again

It is a Qt "popup" window, so clicking anywhere outside closes it, like the
click-outside-to-dismiss monitor in the original.
"""

import os
import webbrowser
from datetime import datetime

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from spooky.core.app_configuration import (
    AVAILABLE_CLAUDE_MODELS,
    AVAILABLE_PUSH_TO_TALK_SHORTCUTS,
    AVAILABLE_VOICE_SPEEDS,
    AVAILABLE_VOICES,
)
from spooky.core.start_with_windows import can_start_with_windows, is_start_with_windows_enabled, set_start_with_windows
from spooky.voice.microphone_capture import list_microphone_names
from spooky.core.windows_permissions import has_microphone_permission, open_microphone_privacy_settings
from spooky.ui.buddy_overlay_window import CompanionVoiceState

PANEL_WIDTH = 320
CHOICE_BOX_WIDTH = 170
PANEL_CORNER_RADIUS = 14
PANEL_BACKGROUND_COLOR = QColor(24, 24, 27)
PERMISSION_POLL_INTERVAL_MILLISECONDS = 1500
# Matches the Pro plan on the website and the Stripe price.
PRO_PLAN_PRICE_TEXT = "$19 a month"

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
QPushButton:disabled { color: #A1A1AA; }
QPushButton#selectedModelButton { background: #3380FF; border: none; }
QPushButton#linkButton { background: transparent; border: none; color: #A1A1AA; padding: 2px; }
QPushButton#linkButton:hover { color: #FFFFFF; }
QPushButton#closeButton { background: transparent; border: none; color: #A1A1AA; font-size: 14px; padding: 0 4px; }
QPushButton#closeButton:hover { color: #FFFFFF; }
QLineEdit { color: #FFFFFF; background: #18181B; border: 1px solid #3F3F46; border-radius: 8px; padding: 6px; }
QCheckBox { color: #E4E4E7; font-family: 'Segoe UI'; font-size: 12px; }
QComboBox { color: #FFFFFF; background: #27272A; border: 1px solid #3F3F46; border-radius: 8px;
            padding: 4px 8px; font-family: 'Segoe UI'; font-size: 12px; }
QComboBox:hover { background: #3F3F46; }
QComboBox::drop-down { border: none; width: 16px; }
QComboBox QAbstractItemView { color: #FFFFFF; background: #27272A; selection-background-color: #3380FF;
                              border: 1px solid #3F3F46; outline: none; }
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


def _format_reset_date(usage_resets_at: str) -> str:
    """Turns the worker's "2026-11-01T00:00:00.000Z" into "November 1"."""
    try:
        reset_moment = datetime.fromisoformat(usage_resets_at.replace("Z", "+00:00"))
    except ValueError:
        return "the 1st"
    return f"{reset_moment:%B} {reset_moment.day}"


def _account_limit_messages(account_status) -> tuple[str, ...]:
    """Explicitly say why a request is paused and when that allowance returns."""
    messages = []
    if account_status.is_pro:
        if account_status.questions_left_this_month == 0:
            reset_date = _format_reset_date(account_status.renewal_at or account_status.usage_resets_at)
            messages.append(f"You've used this cycle's question credits. They reset {reset_date}.")
        elif account_status.question_credits_left_today == 0:
            messages.append("You've reached today's Pro question-credit limit. It resets at 00:00 UTC.")
        if account_status.task_credits_left_today == 0 and account_status.task_credits_left > 0:
            messages.append("Today's task credit is used. Another is available at 00:00 UTC.")
    elif account_status.is_out_of_questions:
        messages.append(f"You've used this month's free question credits. They reset {_format_reset_date(account_status.usage_resets_at)}.")
    elif account_status.question_credits_left_today == 0:
        messages.append(
            f"You've reached today's free question-credit limit. It resets at 00:00 UTC; "
            f"{account_status.questions_left_this_month} monthly credits remain."
        )
    return tuple(messages)


def _make_button(text: str, object_name: str | None = None) -> QPushButton:
    button = QPushButton(text)
    if object_name:
        button.setObjectName(object_name)
    # All buttons show a pointer cursor on hover, as in the original's conventions.
    button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
    return button


def tidy_microphone_name(microphone_name: str) -> str:
    """Windows cuts these names at 31 characters, often inside the brackets: "Microphone Array (Intel® Smart "."""
    name_before_bracket, bracket, rest = microphone_name.partition(" (")
    return name_before_bracket if bracket and ")" not in rest else microphone_name.strip()


class CompanionPanelWindow(QWidget):
    def __init__(self, companion_manager) -> None:
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(PANEL_WIDTH)
        self.setStyleSheet(PANEL_STYLE_SHEET)

        self.companion_manager = companion_manager
        self.has_microphone_permission = has_microphone_permission()

        # Sign-in steps (proxy mode). The panel is rebuilt often, so what was typed is kept here.
        self.sign_in_email_draft = ""
        self.sign_in_email_waiting_for_code: str | None = None
        self.sign_in_code_draft = ""
        self.account_message_text = ""
        self.is_account_message_an_error = False
        self.is_account_request_running = False

        self.panel_layout = QVBoxLayout(self)
        self.panel_layout.setContentsMargins(18, 16, 18, 16)
        self.panel_layout.setSpacing(10)

        self.status_label = _make_label("", "statusText", word_wrap=False)
        self._rebuild_contents()

        companion_manager.voice_state_changed.connect(self._update_status_label)
        companion_manager.panel_dismiss_requested.connect(self.hide)
        companion_manager.account_changed.connect(self._handle_account_changed)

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
        if self.companion_manager.spooky_account.is_signed_in:
            # Questions left, or Pro after paying in the browser; the panel updates when it arrives.
            self.companion_manager.refresh_account_in_background()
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
        if self.companion_manager.spooky_account.is_required:
            self._add_account_section()
        if not self.companion_manager.has_completed_onboarding:
            self._add_email_and_start_section()
        self._add_permissions_section()
        self._add_settings_section()
        if self.companion_manager.app_configuration.support_email:
            self._add_support_button()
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
                    f"{self.companion_manager.push_to_talk_shortcut_text}.",
                    "mutedText",
                )
            )
        elif not self.has_microphone_permission:
            self.panel_layout.addWidget(_make_label("Permissions needed", "warningText"))
            self.panel_layout.addWidget(
                _make_label("Microphone access was turned off. Grant it below to keep using Spooky.", "mutedText")
            )
        else:
            self.panel_layout.addWidget(_make_label(f"Hold {self.companion_manager.push_to_talk_shortcut_text} to talk."))

    def _add_email_and_start_section(self) -> None:
        if self.companion_manager.needs_sign_in:
            self.panel_layout.addWidget(_make_label("Sign in above, then hit Start to meet Spooky.", "mutedText"))
            start_button = _make_button("Start", "primaryButton")
            start_button.setEnabled(False)
            self.panel_layout.addWidget(start_button)
            return
        needs_email_step = (
            bool(self.companion_manager.app_configuration.email_signup_url)
            and not self.companion_manager.user_preferences.submitted_email
            and not self.companion_manager.spooky_account.is_required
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

    def _add_account_section(self) -> None:
        self.panel_layout.addSpacing(4)
        self.panel_layout.addWidget(_make_label("ACCOUNT", "sectionHeading"))
        if self.companion_manager.spooky_account.is_signed_in:
            self._add_signed_in_account()
        elif self.sign_in_email_waiting_for_code is None:
            self._add_sign_in_email_step()
        else:
            self._add_sign_in_code_step()
        if self.account_message_text:
            self.panel_layout.addWidget(
                _make_label(self.account_message_text, "warningText" if self.is_account_message_an_error else "mutedText")
            )

    def _add_sign_in_email_step(self) -> None:
        self.panel_layout.addWidget(
            _make_label("Sign in with your email to start asking. We'll email you a 6-digit code, no password.", "mutedText")
        )
        email_row = QHBoxLayout()
        email_input = QLineEdit(self.sign_in_email_draft)
        email_input.setPlaceholderText("you@example.com")
        send_code_button = _make_button("Send code", "primaryButton")

        def send_code() -> None:
            email = email_input.text().strip()
            if not email:
                return
            self.sign_in_email_draft = email
            self._start_account_request(
                send_code_button,
                "Sending…",
                lambda: self.companion_manager.spooky_account.request_sign_in_code(email),
                on_success=lambda request_result: self._show_sign_in_code_step(email),
            )

        send_code_button.clicked.connect(send_code)
        email_input.returnPressed.connect(send_code)
        email_row.addWidget(email_input, 1)
        email_row.addWidget(send_code_button)
        self.panel_layout.addLayout(email_row)
        # The input as context: if the panel is rebuilt first, Qt drops the call with the old input.
        QTimer.singleShot(0, email_input, email_input.setFocus)

    def _show_sign_in_code_step(self, email: str) -> None:
        self.sign_in_email_waiting_for_code = email
        self.sign_in_code_draft = ""
        self._set_account_message(f"We sent a code to {email}. It works for 10 minutes.", is_error=False)

    def _add_sign_in_code_step(self) -> None:
        email = self.sign_in_email_waiting_for_code
        self.panel_layout.addWidget(_make_label(f"Type the 6-digit code we emailed to {email}."))
        code_row = QHBoxLayout()
        code_input = QLineEdit(self.sign_in_code_draft)
        code_input.setPlaceholderText("123456")
        sign_in_button = _make_button("Sign in", "primaryButton")

        def sign_in() -> None:
            code = code_input.text().strip()
            if not code:
                return
            self.sign_in_code_draft = code
            self._start_account_request(
                sign_in_button,
                "Signing in…",
                lambda: self.companion_manager.spooky_account.verify_sign_in_code(email, code),
                on_success=self._finish_sign_in,
            )

        sign_in_button.clicked.connect(sign_in)
        code_input.returnPressed.connect(sign_in)
        code_row.addWidget(code_input, 1)
        code_row.addWidget(sign_in_button)
        self.panel_layout.addLayout(code_row)

        links_row = QHBoxLayout()
        other_email_button = _make_button("Use another email", "linkButton")
        other_email_button.clicked.connect(self._go_back_to_sign_in_email_step)
        links_row.addWidget(other_email_button)
        links_row.addStretch(1)
        new_code_button = _make_button("Send a new code", "linkButton")
        new_code_button.clicked.connect(
            lambda: self._start_account_request(
                new_code_button,
                "Sending…",
                lambda: self.companion_manager.spooky_account.request_sign_in_code(email),
                on_success=lambda request_result: self._show_sign_in_code_step(email),
            )
        )
        links_row.addWidget(new_code_button)
        self.panel_layout.addLayout(links_row)
        QTimer.singleShot(0, code_input, code_input.setFocus)

    def _go_back_to_sign_in_email_step(self) -> None:
        self.sign_in_email_waiting_for_code = None
        self._set_account_message("", is_error=False)
        self._rebuild_contents()

    def _finish_sign_in(self, account_status) -> None:
        self.sign_in_email_waiting_for_code = None
        self.sign_in_code_draft = ""
        self._set_account_message("", is_error=False)

    def _add_signed_in_account(self) -> None:
        spooky_account = self.companion_manager.spooky_account
        account_status = spooky_account.account_status

        email_row = QHBoxLayout()
        email_row.addWidget(_make_label(spooky_account.signed_in_email or "Signed in", word_wrap=False))
        email_row.addStretch(1)
        if account_status is not None:
            email_row.addWidget(
                _make_label("Pro" if account_status.is_pro else "Free", "grantedText" if account_status.is_pro else "mutedText", word_wrap=False)
            )
        self.panel_layout.addLayout(email_row)

        if account_status is None:
            self.panel_layout.addWidget(_make_label("Checking your plan…", "mutedText"))
        elif account_status.is_pro:
            renewal_text = (
                f" · renews { _format_reset_date(account_status.renewal_at) }"
                if account_status.renewal_at and not account_status.cancel_at_period_end
                else " · ends at the paid period end" if account_status.cancel_at_period_end else ""
            )
            self.panel_layout.addWidget(
                _make_label(
                    f"{account_status.questions_left_this_month} of {account_status.questions_per_month} question credits this cycle · "
                    f"{account_status.question_credits_left_today} of {account_status.question_credits_per_day} today (resets 00:00 UTC)\n"
                    f"{account_status.task_credits_left} of {account_status.task_credits_per_month} task credits · "
                    f"{account_status.task_credits_left_today} available today · "
                    f"{ 'payment retrying' if account_status.subscription_status == 'past_due' else 'Pro active' }{renewal_text}",
                    "mutedText",
                )
            )
            for message in _account_limit_messages(account_status):
                self.panel_layout.addWidget(_make_label(message, "warningText"))
            manage_plan_button = _make_button("Manage plan")
            manage_plan_button.clicked.connect(
                lambda: self._open_billing_page(manage_plan_button, spooky_account.create_billing_portal_url, "")
            )
            self.panel_layout.addWidget(manage_plan_button)
        else:
            reset_date_text = _format_reset_date(account_status.usage_resets_at)
            for message in _account_limit_messages(account_status):
                self.panel_layout.addWidget(_make_label(message, "warningText"))
            else:
                self.panel_layout.addWidget(
                    _make_label(
                        f"{account_status.questions_left_this_month} of {account_status.questions_per_month} free question credits left this month · "
                        f"{account_status.question_credits_left_today} of {account_status.question_credits_per_day} today (resets 00:00 UTC).\n"
                        f"Resets {reset_date_text}; free accounts have no task credits.",
                        "mutedText",
                    )
                )
            if account_status.can_upgrade:
                upgrade_button = _make_button(f"Upgrade to Pro · {PRO_PLAN_PRICE_TEXT}", "primaryButton")
                upgrade_button.clicked.connect(
                    lambda: self._open_billing_page(
                        upgrade_button,
                        spooky_account.create_checkout_url,
                        "Finish upgrading in your browser. Spooky switches to Pro as soon as the payment goes through.",
                    )
                )
                self.panel_layout.addWidget(upgrade_button)

        sign_out_row = QHBoxLayout()
        sign_out_row.addStretch(1)
        sign_out_button = _make_button("Sign out", "linkButton")
        sign_out_button.clicked.connect(self._sign_out)
        sign_out_row.addWidget(sign_out_button)
        self.panel_layout.addLayout(sign_out_row)
        device_button = _make_button("Manage signed-in devices", "linkButton")
        device_button.clicked.connect(lambda: self._load_device_sessions(device_button))
        self.panel_layout.addWidget(device_button)
        revoke_devices_button = _make_button("Sign out other devices", "linkButton")
        revoke_devices_button.clicked.connect(lambda: self._confirm_revoke_other_sessions(revoke_devices_button))
        self.panel_layout.addWidget(revoke_devices_button)
        delete_button = _make_button("Delete account…", "linkButton")
        delete_button.clicked.connect(lambda: self._confirm_account_deletion(delete_button))
        self.panel_layout.addWidget(delete_button)

    def _open_billing_page(self, clicked_button: QPushButton, create_page_url, message_once_open: str) -> None:
        """Stripe Checkout or the Customer Portal, opened in the browser."""

        def open_page(page_url: str) -> None:
            webbrowser.open(page_url)
            self._set_account_message(message_once_open, is_error=False)

        self._start_account_request(clicked_button, "Opening…", create_page_url, on_success=open_page)

    def _sign_out(self) -> None:
        self.sign_in_email_draft = ""
        self._set_account_message("", is_error=False)
        self.companion_manager.sign_out()

    def _load_device_sessions(self, button: QPushButton) -> None:
        account = self.companion_manager.spooky_account
        if account is None:
            return
        self._start_account_request(
            button,
            "Loading…",
            account.list_sessions,
            lambda sessions: self._show_device_sessions(button, sessions),
        )

    def _show_device_sessions(self, button: QPushButton, sessions: list[dict]) -> None:
        if not sessions:
            message = "There are no active device sessions."
        else:
            lines = []
            for session in sessions:
                current = " (this device)" if session.get("current") else ""
                label = session.get("device_label") or "Spooky app"
                issued = session.get("issued_at")
                if issued:
                    label += f" · signed in {datetime.fromtimestamp(issued).strftime('%b %d, %Y')}"
                lines.append(f"• {label}{current}")
            message = "\n".join(lines)
        QMessageBox.information(self, "Signed-in devices", message)

    def _confirm_revoke_other_sessions(self, button: QPushButton) -> None:
        account = self.companion_manager.spooky_account
        if account is None:
            return
        answer = QMessageBox.question(
            self,
            "Sign out other devices?",
            "Other signed-in devices will need to sign in again. This device stays signed in.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._start_account_request(
            button,
            "Signing out…",
            account.revoke_other_sessions,
            lambda count: self._set_account_message(f"Signed out {count} other device session(s).", is_error=False),
        )

    def _confirm_account_deletion(self, button: QPushButton) -> None:
        account = self.companion_manager.spooky_account
        if account is None:
            return
        answer = QMessageBox.warning(
            self,
            "Delete Spooky account?",
            "This cancels Pro immediately and permanently deletes your Spooky account, credits, and app data. Billing records Stripe must retain may remain there. This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._start_account_request(
            button,
            "Deleting…",
            account.delete_account,
            lambda _result: self._finish_account_deletion(),
        )

    def _finish_account_deletion(self) -> None:
        self.companion_manager.delete_account_local_data()
        self._set_account_message("Account and local conversation data deleted.", is_error=False)

    def _start_account_request(self, clicked_button: QPushButton, busy_text: str, account_request, on_success) -> None:
        """Runs the account call in the background, with the button showing it's busy meanwhile."""
        if self.is_account_request_running:
            return
        self.is_account_request_running = True
        clicked_button.setEnabled(False)
        clicked_button.setText(busy_text)

        def handle_success(request_result) -> None:
            self.is_account_request_running = False
            on_success(request_result)
            self._rebuild_contents()

        def handle_failure(error: Exception) -> None:
            self.is_account_request_running = False
            self._set_account_message(str(error) or "Something went wrong. Try again.", is_error=True)
            self._rebuild_contents()

        self.companion_manager.run_account_request_in_background(account_request, handle_success, handle_failure)

    def _set_account_message(self, message_text: str, is_error: bool) -> None:
        self.account_message_text = message_text
        self.is_account_message_an_error = is_error

    def _handle_account_changed(self) -> None:
        # A request in progress rebuilds the panel itself when it finishes.
        if self.isVisible() and not self.is_account_request_running:
            self._rebuild_contents()

    def _add_permissions_section(self) -> None:
        if self.has_microphone_permission:
            return  # Nothing to do, so no room taken: only the microphone ever needs granting.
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

        hands_free_checkbox = QCheckBox("Hands-free: answers \"hey spooky\"")
        hands_free_checkbox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        hands_free_checkbox.setChecked(self.companion_manager.is_hands_free_enabled)
        hands_free_checkbox.toggled.connect(self.companion_manager.set_hands_free_enabled)
        self.panel_layout.addWidget(hands_free_checkbox)

        captions_checkbox = QCheckBox("Captions while Spooky talks")
        captions_checkbox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        captions_checkbox.setChecked(self.companion_manager.are_captions_enabled)
        captions_checkbox.toggled.connect(self.companion_manager.set_captions_enabled)
        self.panel_layout.addWidget(captions_checkbox)

        self.panel_layout.addWidget(_make_label("Tap ctrl 3 times for hands-free, twice to type a question. Hold ctrl + win to dictate into any app.", "mutedText"))

        if can_start_with_windows():
            start_with_windows_checkbox = QCheckBox("Start with Windows")
            start_with_windows_checkbox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            start_with_windows_checkbox.setChecked(is_start_with_windows_enabled())
            start_with_windows_checkbox.toggled.connect(set_start_with_windows)
            self.panel_layout.addWidget(start_with_windows_checkbox)

        self._add_choice_row(
            "Voice",
            [(voice_id, voice_name) for voice_id, voice_name in AVAILABLE_VOICES.items()],
            self.companion_manager.user_preferences.selected_voice_id,
            self.companion_manager.set_selected_voice,
        )
        self._add_choice_row(
            "Speed",
            [(speed, speed_name) for speed, speed_name in AVAILABLE_VOICE_SPEEDS.items()],
            self.companion_manager.user_preferences.voice_speed,
            self.companion_manager.set_voice_speed,
        )
        saved_microphone_name = self.companion_manager.user_preferences.selected_microphone_name
        microphone_names = list_microphone_names()
        if saved_microphone_name and saved_microphone_name not in microphone_names:
            # Unplugged for now: keep it on the list so the choice isn't silently lost.
            microphone_names.append(saved_microphone_name)
        self._add_choice_row(
            "Microphone",
            [("", "Windows default")] + [(microphone_name, tidy_microphone_name(microphone_name)) for microphone_name in microphone_names],
            saved_microphone_name,
            self.companion_manager.set_selected_microphone,
        )
        self._add_choice_row(
            "Talk shortcut",
            [(shortcut, shortcut.replace("+", " + ")) for shortcut in AVAILABLE_PUSH_TO_TALK_SHORTCUTS],
            self.companion_manager.push_to_talk_shortcut_text.replace(" ", ""),
            self._select_shortcut,
        )

        speech_row = QHBoxLayout()
        speech_row.addWidget(_make_label("Speech to Text", word_wrap=False))
        speech_row.addStretch(1)
        speech_row.addWidget(
            _make_label(self.companion_manager.transcription_provider.display_name, "mutedText", word_wrap=False)
        )
        self.panel_layout.addLayout(speech_row)

        self.panel_layout.addWidget(_make_label("Model", word_wrap=False))
        model_row = QHBoxLayout()
        account = self.companion_manager.spooky_account
        account_status = account.account_status if account is not None else None
        is_free_proxy_account = self.companion_manager.app_configuration.is_using_worker_proxy and (
            account_status is None or not account_status.is_pro
        )
        selectable_models = (
            {"claude-haiku-5-5": AVAILABLE_CLAUDE_MODELS["claude-haiku-5-5"]}
            if is_free_proxy_account
            else AVAILABLE_CLAUDE_MODELS
        )
        selected_model = self.companion_manager.selected_claude_model
        if selected_model not in selectable_models:
            selected_model = "claude-haiku-5-5"
        for model_id, model_display_name in selectable_models.items():
            short_model_name = model_display_name.split(" (")[0]
            is_selected_model = model_id == selected_model
            model_button = _make_button(short_model_name, "selectedModelButton" if is_selected_model else None)
            model_button.clicked.connect(
                lambda checked=False, chosen_model_id=model_id: self._select_model(chosen_model_id)
            )
            model_row.addWidget(model_button)
        self.panel_layout.addLayout(model_row)
        if is_free_proxy_account:
            self.panel_layout.addWidget(_make_label("Pro unlocks Auto and Sonnet; guided tasks also use Pro credits.", "mutedText"))
        self._add_memory_row()

    def _add_choice_row(self, label_text: str, choices: list, current_value, on_chosen) -> None:
        choice_row = QHBoxLayout()
        choice_row.addWidget(_make_label(label_text, word_wrap=False))
        choice_row.addStretch(1)
        choice_box = QComboBox()
        choice_box.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        choice_box.setFixedWidth(CHOICE_BOX_WIDTH)
        for value, display_name in choices:
            choice_box.addItem(display_name, value)
        current_index = next((index for index, (value, _) in enumerate(choices) if value == current_value), 0)
        choice_box.setCurrentIndex(current_index)
        # activated, not currentIndexChanged: only when the user picks, never while building.
        choice_box.activated.connect(lambda index: on_chosen(choice_box.itemData(index)))
        choice_row.addWidget(choice_box)
        self.panel_layout.addLayout(choice_row)

    def _select_shortcut(self, shortcut_text: str) -> None:
        self.companion_manager.set_push_to_talk_shortcut(shortcut_text)
        self._rebuild_contents()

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

    def _add_support_button(self) -> None:
        support_button = _make_button("Contact support")
        support_button.clicked.connect(
            lambda: webbrowser.open(f"mailto:{self.companion_manager.app_configuration.support_email}")
        )
        self.panel_layout.addWidget(support_button)

    def _add_footer(self) -> None:
        footer_row = QHBoxLayout()
        quit_button = _make_button("Quit Spooky", "linkButton")
        quit_button.clicked.connect(QApplication.quit)
        footer_row.addWidget(quit_button)
        footer_row.addStretch(1)
        if self.companion_manager.has_completed_onboarding:
            replay_button = _make_button("Take the tour again", "linkButton")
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
