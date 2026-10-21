"""
Permission checks. Windows stand-in for the permission helpers in
WindowPositionManager.swift.

macOS needed four grants (accessibility, screen recording, screen content,
microphone). Windows needs no permission for screenshots or a keyboard hook,
so only the microphone privacy switch matters.
"""

import logging
import os
import sys

logger = logging.getLogger(__name__)

MICROPHONE_CONSENT_REGISTRY_PATH = (
    r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
)


def _read_consent_value(registry_subkey_path: str) -> str | None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, registry_subkey_path) as registry_key:
            consent_value, _ = winreg.QueryValueEx(registry_key, "Value")
            return str(consent_value)
    except OSError:
        return None


def has_microphone_permission() -> bool:
    """
    True unless the user turned off microphone access for desktop apps.
    Both switches have to allow it: "Microphone access" and
    "Let desktop apps access your microphone" (the NonPackaged key).
    """
    if sys.platform != "win32":
        return True
    overall_consent = _read_consent_value(MICROPHONE_CONSENT_REGISTRY_PATH)
    desktop_apps_consent = _read_consent_value(MICROPHONE_CONSENT_REGISTRY_PATH + r"\NonPackaged")
    return overall_consent != "Deny" and desktop_apps_consent != "Deny"


def open_microphone_privacy_settings() -> None:
    os.startfile("ms-settings:privacy-microphone")


def open_speech_privacy_settings() -> None:
    os.startfile("ms-settings:privacy-speech")
