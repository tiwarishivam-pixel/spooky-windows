"""
Starting Spooky when the user signs in to Windows: a value under the per-user Run
key, the same one the installer's "start at sign-in" option writes. Only offered in
the installed app, because a source checkout has no single program to start.
"""

import logging
import sys

logger = logging.getLogger(__name__)

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "Spooky"


def can_start_with_windows() -> bool:
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def is_start_with_windows_enabled() -> bool:
    if not can_start_with_windows():
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH) as run_key:
            winreg.QueryValueEx(run_key, RUN_VALUE_NAME)
        return True
    except OSError:
        return False


def set_start_with_windows(enabled: bool) -> None:
    if not can_start_with_windows():
        return
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as run_key:
            if enabled:
                winreg.SetValueEx(run_key, RUN_VALUE_NAME, 0, winreg.REG_SZ, f'"{sys.executable}"')
            else:
                try:
                    winreg.DeleteValue(run_key, RUN_VALUE_NAME)
                except FileNotFoundError:
                    pass
    except OSError as error:
        logger.warning("Could not change start with Windows (%s)", type(error).__name__)
