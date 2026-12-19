"""The installed app checks in the background and restarts only between sessions."""

import logging
import threading

from PySide6.QtCore import QObject, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication

from spooky import __version__
from spooky.core.app_configuration import APP_DATA_DIRECTORY
from spooky.core.updates import check_for_update, launch_update
from spooky.ui.buddy_overlay_window import CompanionVoiceState

logger = logging.getLogger(__name__)


def busy(manager, panel) -> bool:
    return bool(
        panel.busy_message or panel.isVisible() or manager.question_composer.isVisible()
        or manager.voice_state != CompanionVoiceState.IDLE or manager.microphone_check is not None
        or manager.active_transcription_session is not None or manager.is_push_to_talk_held
        or manager.current_response_cancellation_event is not None or manager.pending_pointing_refinement_count
        or manager.elevenlabs_tts_client.is_playing or manager.walkthrough_controller.is_active
        or manager.buddy_overlay_window.is_busy_navigating
        or manager.action_center.running_jobs or manager.action_center.is_driving
        or manager.action_center.permission_card is not None or manager.tour_card.isVisible()
        or QApplication.activeModalWidget() or QApplication.activePopupWidget()
    )


class UpdateController(QObject):
    def __init__(self, tray, menu):
        super().__init__(tray)
        self.tray = tray
        self.manager = tray.companion_manager
        self.pending = None
        self.checking = False
        self.manual = False
        menu.addAction(QAction(f"Spooky {__version__}", menu, enabled=False))
        self.check = menu.addAction("Check for updates")
        self.check.triggered.connect(self.check_now)
        self.automatic = menu.addAction("Update automatically when idle")
        self.automatic.setCheckable(True)
        self.automatic.setChecked(self.manager.user_preferences.automatic_updates)
        self.automatic.toggled.connect(self.set_automatic)
        self.poll = QTimer(self)
        self.poll.setInterval(4 * 60 * 60 * 1000)
        self.poll.timeout.connect(self.check_automatically)
        self.poll.start()
        QTimer.singleShot(30000, self.check_automatically)
        self.install = QTimer(self)
        self.install.setSingleShot(True)
        self.install.timeout.connect(self.apply_when_idle)

    def set_automatic(self, enabled):
        self.manager.user_preferences.automatic_updates = enabled
        if enabled:
            self.check_automatically()
        else:
            self.manual = False
            self.install.stop()
            if self.pending:
                self.check.setText(f"Install Spooky {self.pending[0].version} and restart")

    def check_automatically(self):
        if self.automatic.isChecked():
            self.start_check()

    def check_now(self):
        self.manual = True
        if self.pending:
            self.install.start(500)
        else:
            self.start_check()

    def start_check(self):
        if self.checking:
            return
        if self.pending:
            if not self.install.isActive():
                self.install.start(60000)
            return
        self.checking = True
        self.check.setEnabled(False)
        self.check.setText("Checking for updates…")

        def worker():
            try:
                result = check_for_update(APP_DATA_DIRECTORY / "updates")
            except Exception as error:
                logger.warning("Update check failed (%s)", type(error).__name__)
                self.manager.main_thread_invoker.run_later(self.failed)
            else:
                self.manager.main_thread_invoker.run_later(lambda: self.checked(result))

        threading.Thread(target=worker, daemon=True, name="Spooky updates").start()

    def failed(self):
        if self.manual or self.pending:
            self.tray.showMessage("Spooky", "Couldn’t install a verified update. You can keep using Spooky.")
        self.checking = self.manual = False
        self.pending = None
        self.check.setEnabled(True)
        self.check.setText("Update unavailable · Retry")

    def checked(self, result):
        self.checking = False
        self.check.setEnabled(True)
        self.pending = result
        if not result:
            self.check.setText("Check for updates")
            if self.manual:
                self.tray.showMessage("Spooky", f"Version {__version__} is up to date.")
            self.manual = False
            return
        version = result[0].version
        self.check.setText(f"Install Spooky {version} and restart")
        if self.automatic.isChecked():
            self.tray.showMessage("Update ready", f"Spooky {version} will restart when idle in a minute or later. "
                                   "Turn off automatic updates in the tray to postpone.")
            self.install.start(60000)
        elif self.manual:
            self.tray.showMessage("Update ready", f"Choose Install Spooky {version} in the tray menu to restart.")
        self.manual = False

    def apply_when_idle(self):
        if not self.pending or not (self.manual or self.automatic.isChecked()):
            return
        if busy(self.manager, self.tray.companion_panel_window):
            if self.manual:
                self.tray.showMessage("Spooky", "Finish your current task before restarting. Try again when ready.")
                self.manual = False
            if self.automatic.isChecked():
                self.install.start(30000)
            return
        try:
            launch_update(*self.pending)
        except (OSError, ValueError):
            self.failed()
            return
        QApplication.quit()
