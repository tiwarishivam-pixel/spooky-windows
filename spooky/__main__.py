"""
Entry point: `python -m spooky`. Port of leanring_buddyApp.swift.

A tray-only app: no main window, no taskbar button. Closing the last window
must not quit, because the overlay is the only window and it hides often.
"""

import logging
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from spooky.core.app_configuration import (
    APP_DATA_DIRECTORY,
    ConfigurationError,
    UserPreferences,
    load_app_configuration,
)


def configure_logging() -> None:
    APP_DATA_DIRECTORY.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(APP_DATA_DIRECTORY / "spooky.log", encoding="utf-8"),
        ],
    )
    # The HTTP libraries log every request at INFO; keep the log about Spooky.
    for noisy_logger_name in ("httpx", "httpx2", "httpcore", "websockets"):
        logging.getLogger(noisy_logger_name).setLevel(logging.WARNING)


def main() -> int:
    configure_logging()
    application = QApplication(sys.argv)
    application.setApplicationName("Spooky")
    application.setQuitOnLastWindowClosed(False)

    try:
        app_configuration = load_app_configuration()
    except ConfigurationError as error:
        QMessageBox.critical(None, "Spooky setup", f"{error}\n\nSee .env.example in the project folder.")
        return 1

    # Imported after QApplication exists, since these modules create Qt objects.
    from spooky.core.companion_manager import CompanionManager
    from spooky.ui.tray_icon import SpookyTrayIcon

    companion_manager = CompanionManager(app_configuration, UserPreferences())
    push_to_talk_shortcut_text = " + ".join(app_configuration.push_to_talk_modifier_keys)
    tray_icon = SpookyTrayIcon(companion_manager, push_to_talk_shortcut_text)
    tray_icon.show()

    companion_manager.start()
    # First launch: open the panel so the user sees the intro and the Start button.
    # Through the worker, also whenever nobody is signed in, since nothing works until they are.
    if not companion_manager.has_completed_onboarding or companion_manager.needs_sign_in:
        tray_icon.show_panel()
    application.aboutToQuit.connect(companion_manager.stop)
    logging.getLogger(__name__).info(
        "Spooky running (%s mode). Hold %s and talk.",
        "worker proxy" if app_configuration.is_using_worker_proxy else "direct API key",
        push_to_talk_shortcut_text,
    )
    return application.exec()


if __name__ == "__main__":
    sys.exit(main())
