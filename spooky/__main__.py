"""
Entry point: `python -m spooky`. Port of leanring_buddyApp.swift.

A tray-only app: no main window, no taskbar button. Closing the last window
must not quit, because the overlay is the only window and it hides often.
"""

import logging
import os
import sys
import threading
import urllib.request

from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication, QMessageBox

from spooky.core.app_configuration import (
    APP_DATA_DIRECTORY,
    ConfigurationError,
    UserPreferences,
    load_app_configuration,
)


def configure_logging() -> None:
    APP_DATA_DIRECTORY.mkdir(parents=True, exist_ok=True)
    log_handlers: list[logging.Handler] = [logging.FileHandler(APP_DATA_DIRECTORY / "spooky.log", encoding="utf-8")]
    # The installed Spooky.exe has no console, so sys.stdout is None there.
    if sys.stdout is not None:
        log_handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=log_handlers,
    )
    # The HTTP libraries log every request at INFO; keep the log about Spooky.
    for noisy_logger_name in ("httpx", "httpx2", "httpcore", "websockets"):
        logging.getLogger(noisy_logger_name).setLevel(logging.WARNING)


def log_uncaught_exceptions() -> None:
    """A crash on any thread leaves a trace in spooky.log, which is what a bug report starts from."""

    def log_exception(exception_type, exception, exception_traceback) -> None:
        logging.getLogger(__name__).critical("Uncaught exception", exc_info=(exception_type, exception, exception_traceback))

    sys.excepthook = log_exception
    threading.excepthook = lambda hook_arguments: log_exception(
        hook_arguments.exc_type, hook_arguments.exc_value, hook_arguments.exc_traceback
    )


def use_windows_proxy_settings() -> None:
    """
    On office networks everything must go through the proxy set in Windows, but the HTTP and
    websocket libraries only read the environment. urllib can read Windows' setting, so copy it.
    """
    for scheme, proxy_url in urllib.request.getproxies().items():
        if scheme in ("http", "https"):
            os.environ.setdefault(f"{scheme.upper()}_PROXY", proxy_url)


def main() -> int:
    configure_logging()
    log_uncaught_exceptions()
    use_windows_proxy_settings()
    application = QApplication(sys.argv)
    application.setApplicationName("Spooky")
    application.setQuitOnLastWindowClosed(False)

    # Two copies would both hear the shortcut and both answer. A copy that crashed leaves its
    # lock behind, and Qt checks whether that process is still alive before believing it.
    APP_DATA_DIRECTORY.mkdir(parents=True, exist_ok=True)
    single_copy_lock = QLockFile(str(APP_DATA_DIRECTORY / "spooky.lock"))
    single_copy_lock.setStaleLockTime(0)
    if not single_copy_lock.tryLock(0):
        logging.getLogger(__name__).info("Spooky is already running, so this copy is closing")
        QMessageBox.information(None, "Spooky", "Spooky is already running. Look for its icon in the system tray.")
        return 0

    try:
        app_configuration = load_app_configuration()
    except ConfigurationError as error:
        logging.getLogger(__name__).error("Configuration error: %s", error)
        if getattr(sys, "frozen", False):
            advice = "This copy of Spooky was built without its settings. Reinstall it from the website."
        else:
            advice = "See .env.example in the project folder."
        QMessageBox.critical(None, "Spooky setup", f"{error}\n\n{advice}")
        return 1

    # Imported after QApplication exists, since these modules create Qt objects.
    from spooky.core.companion_manager import CompanionManager
    from spooky.ui.tray_icon import SpookyTrayIcon

    companion_manager = CompanionManager(app_configuration, UserPreferences())
    tray_icon = SpookyTrayIcon(companion_manager)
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
        companion_manager.push_to_talk_shortcut_text,
    )
    return application.exec()


if __name__ == "__main__":
    sys.exit(main())
