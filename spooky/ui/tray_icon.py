"""
System tray icon and menu. Windows stand-in for MenuBarPanelManager.swift and
CompanionPanelView.swift (the macOS menu bar panel).
"""

import os

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAction, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from spooky.core.app_configuration import APP_DATA_DIRECTORY
from spooky.ui.buddy_overlay_window import CompanionVoiceState
from spooky.core.companion_manager import CompanionManager
from spooky.ui.cat_face import CAT_FACE_BOTTOM_EXTENT, CAT_FACE_TOP_EXTENT, paint_cat_face
from spooky.ui.companion_panel_window import CompanionPanelWindow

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
    # Whiskers would turn to noise at 16 px, so the tray cat goes without them.
    # The face is sized so ears to chin fill the icon, then centered on that height.
    face_size = icon_size * 0.92 / (CAT_FACE_TOP_EXTENT + CAT_FACE_BOTTOM_EXTENT)
    face_center_y = icon_size / 2 + (CAT_FACE_TOP_EXTENT - CAT_FACE_BOTTOM_EXTENT) / 2 * face_size
    paint_cat_face(painter, QPointF(icon_size / 2, face_center_y), face_size, draw_whiskers=False)
    painter.end()
    return QIcon(icon_pixmap)


class SpookyTrayIcon(QSystemTrayIcon):
    """Left click opens the Spooky panel (like clicking the macOS menu bar icon); right click shows a small menu."""

    def __init__(self, companion_manager: CompanionManager, push_to_talk_shortcut_text: str) -> None:
        super().__init__(build_spooky_tray_icon())
        self.companion_manager = companion_manager
        self.push_to_talk_shortcut_text = push_to_talk_shortcut_text
        self.companion_panel_window = CompanionPanelWindow(companion_manager, push_to_talk_shortcut_text)

        tray_menu = QMenu()
        open_panel_action = QAction("Open Spooky", tray_menu)
        open_panel_action.triggered.connect(self.show_panel)
        tray_menu.addAction(open_panel_action)

        open_logs_action = QAction("Open log folder", tray_menu)
        open_logs_action.triggered.connect(lambda: os.startfile(APP_DATA_DIRECTORY))
        tray_menu.addAction(open_logs_action)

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

    def show_panel(self) -> None:
        self.companion_panel_window.show_near(self.geometry())

    def _handle_tray_activated(self, activation_reason) -> None:
        if activation_reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.companion_panel_window.toggle_near(self.geometry())

    def _handle_voice_state_changed(self, voice_state: CompanionVoiceState) -> None:
        self.setToolTip(
            f"Spooky — {STATUS_TEXT_BY_VOICE_STATE[voice_state]}. Hold {self.push_to_talk_shortcut_text} and talk."
        )

    def _show_error_balloon(self, message: str) -> None:
        self.showMessage("Spooky", message, QSystemTrayIcon.MessageIcon.Warning, 8000)
