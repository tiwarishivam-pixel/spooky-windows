"""
System tray icon and menu for Spooky.
"""

import os

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAction, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from spooky.core.app_configuration import APP_DATA_DIRECTORY
from spooky.core.updates import installed_copy
from spooky.ui.update_controller import UpdateController
from spooky.ui.buddy_overlay_window import CompanionVoiceState
from spooky.core.companion_manager import CompanionManager
from spooky.ui.companion_panel_window import CompanionPanelWindow
from spooky.ui.design_system import OVERLAY_CURSOR_BLUE

STATUS_TEXT_BY_VOICE_STATE = {
    CompanionVoiceState.IDLE: "Ready",
    CompanionVoiceState.LISTENING: "Listening",
    CompanionVoiceState.PROCESSING: "Thinking",
    CompanionVoiceState.RESPONDING: "Talking",
}


def build_spooky_tray_icon() -> QIcon:
    icon_size = 64
    icon_pixmap = QPixmap(icon_size, icon_size)
    icon_pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon_pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(icon_size / 2, icon_size / 2)
    painter.rotate(-35)
    triangle_path = QPainterPath(QPointF(0, -26))
    triangle_path.lineTo(22, 18)
    triangle_path.lineTo(-22, 18)
    triangle_path.closeSubpath()
    painter.fillPath(triangle_path, OVERLAY_CURSOR_BLUE)
    painter.end()
    return QIcon(icon_pixmap)


class SpookyTrayIcon(QSystemTrayIcon):
    """Left click opens the Spooky panel. Right click opens the tray menu."""

    def __init__(self, companion_manager: CompanionManager) -> None:
        super().__init__(build_spooky_tray_icon())
        self.companion_manager = companion_manager
        self.companion_panel_window = CompanionPanelWindow(companion_manager)

        tray_menu = QMenu()
        open_panel_action = QAction("Open Spooky", tray_menu)
        open_panel_action.triggered.connect(self.show_panel)
        tray_menu.addAction(open_panel_action)

        type_question_action = QAction("Type a question (tap ctrl twice)", tray_menu)
        type_question_action.triggered.connect(companion_manager.show_question_composer)
        tray_menu.addAction(type_question_action)

        replay = QAction("Replay last lesson", tray_menu, enabled=False)
        replay.triggered.connect(companion_manager.review_lesson)
        companion_manager.lesson_studio.available_changed.connect(replay.setEnabled)
        tray_menu.addAction(replay)

        tray_menu.addAction(QAction("Dictate into any app: hold ctrl + win", tray_menu, enabled=False))

        hands_free_action = QAction("Hands-free: say \"hey spooky\" (tap ctrl 3 times)", tray_menu)
        hands_free_action.setCheckable(True)
        hands_free_action.setChecked(companion_manager.is_hands_free_enabled)
        hands_free_action.toggled.connect(companion_manager.set_hands_free_enabled)
        companion_manager.hands_free_mode_changed.connect(hands_free_action.setChecked)
        tray_menu.addAction(hands_free_action)

        open_logs_action = QAction("Open log folder", tray_menu)
        open_logs_action.triggered.connect(lambda: os.startfile(APP_DATA_DIRECTORY))
        tray_menu.addAction(open_logs_action)

        if installed_copy():
            tray_menu.addSeparator()
            self.updater = UpdateController(self, tray_menu)

        tray_menu.addSeparator()
        quit_action = QAction("Quit Spooky", tray_menu)
        quit_action.triggered.connect(QApplication.quit)
        tray_menu.addAction(quit_action)

        self.tray_menu = tray_menu
        self.setContextMenu(tray_menu)
        self._handle_voice_state_changed(CompanionVoiceState.IDLE)

        self.activated.connect(self._handle_tray_activated)
        companion_manager.voice_state_changed.connect(self._handle_voice_state_changed)
        companion_manager.user_facing_error.connect(self._show_error_balloon)
        companion_manager.api_key_requested.connect(self.show_panel)
        companion_manager.voice_setup_requested.connect(self._show_voice_setup)

    def _show_voice_setup(self) -> None:
        self.companion_panel_window.show_voice_setup(self.geometry())

    def show_panel(self) -> None:
        self.companion_panel_window.show_near(self.geometry())

    def _handle_tray_activated(self, activation_reason) -> None:
        if activation_reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.companion_panel_window.toggle_near(self.geometry())

    def _handle_voice_state_changed(self, voice_state: CompanionVoiceState) -> None:
        self.setToolTip(
            f"Spooky — {STATUS_TEXT_BY_VOICE_STATE[voice_state]}. Hold {self.companion_manager.push_to_talk_shortcut_text} and talk."
        )

    def _show_error_balloon(self, message: str) -> None:
        self.showMessage("Spooky", message, QSystemTrayIcon.MessageIcon.Warning, 8000)
