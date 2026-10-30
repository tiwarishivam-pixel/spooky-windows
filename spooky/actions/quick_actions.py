"""
Small things Spooky can do when asked: open a website or an app, a Settings page,
media keys and volume (HeyClicky's quick actions). Claude asks with a hidden <do> tag.

Deliberately narrow, because a page on screen could try to talk Claude into something:
web links only (never a file or another program's link), apps only from the Start
menu by name, Settings pages only, and never a command line.
"""

import ctypes
import json
import logging
import os
import re
import sys
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

OPEN_URL = "open_url"
OPEN_APP = "open_app"
OPEN_SETTINGS = "open_settings"
MEDIA = "media"
VOLUME = "volume"

# Harmless and instantly undone, so no card asks about them.
ACTIONS_THAT_NEED_NO_PERMISSION = {MEDIA, VOLUME}

VIRTUAL_KEYS_BY_TARGET = {
    MEDIA: {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1},
    VOLUME: {"mute": 0xAD, "down": 0xAE, "up": 0xAF},
}
# Each press moves Windows' volume by 2%.
VOLUME_KEY_PRESSES = 5
KEYEVENTF_KEYUP = 0x0002
SETTINGS_PAGE_PATTERN = re.compile(r"^[a-z0-9-]+$")
# Store apps have no Start menu shortcut to find, but these have their own links.
STORE_APP_LINKS = {"calculator": "calculator:", "calendar": "outlookcal:", "camera": "microsoft.windows.camera:", "store": "ms-windows-store:"}


@dataclass(frozen=True)
class QuickAction:
    kind: str
    target: str

    @property
    def needs_permission(self) -> bool:
        return self.kind not in ACTIONS_THAT_NEED_NO_PERMISSION

    def describe(self) -> str:
        """What the permission card says. Shows the real host, so a link can't pretend to be somewhere else."""
        if self.kind == OPEN_URL:
            return f"Open {urlparse(self.target).hostname} in your browser"
        if self.kind == OPEN_APP:
            return f"Open {self.target}"
        if self.kind == OPEN_SETTINGS:
            return f"Open the Windows settings page: {self.target}"
        return f"{self.kind}: {self.target}"


def parse_quick_action(record_text: str) -> QuickAction | None:
    """None for anything that isn't exactly one of the allowed actions."""
    try:
        record = json.loads(record_text)
        kind, target = record["action"], str(record["target"]).strip()
    except (ValueError, KeyError, TypeError):
        logger.info("Quick action: couldn't read the request")
        return None
    if kind == OPEN_URL:
        parsed_url = urlparse(target)
        is_allowed = parsed_url.scheme in ("http", "https") and bool(parsed_url.hostname)
    elif kind == OPEN_APP:
        is_allowed = bool(target) and "\\" not in target and "/" not in target and len(target) <= 60
    elif kind == OPEN_SETTINGS:
        is_allowed = bool(SETTINGS_PAGE_PATTERN.match(target))
    elif kind in VIRTUAL_KEYS_BY_TARGET:
        is_allowed = target in VIRTUAL_KEYS_BY_TARGET[kind]
    else:
        is_allowed = False
    if not is_allowed:
        logger.info("Quick action refused: %s", kind)
        return None
    return QuickAction(kind, target)


def find_start_menu_shortcut(app_name: str, start_menu_folders: list[Path]) -> Path | None:
    """The app's shortcut by name: an exact match first, then the shortest name containing it."""
    wanted_name = app_name.lower().strip()
    shortcuts = [shortcut for folder in start_menu_folders if folder.is_dir() for shortcut in folder.rglob("*.lnk")]
    exact_matches = [shortcut for shortcut in shortcuts if shortcut.stem.lower() == wanted_name]
    if exact_matches:
        return exact_matches[0]
    # Uninstallers sit in the same folders, and opening one by accident would be awful.
    partial_matches = [
        shortcut
        for shortcut in shortcuts
        if wanted_name in shortcut.stem.lower() and "uninstall" not in shortcut.stem.lower() and "remove" not in shortcut.stem.lower()
    ]
    return min(partial_matches, key=lambda shortcut: len(shortcut.stem), default=None)


def _start_menu_folders() -> list[Path]:
    return [
        Path(os.environ.get(variable, "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        for variable in ("APPDATA", "PROGRAMDATA")
        if os.environ.get(variable)
    ]


def run_quick_action(quick_action: QuickAction) -> bool:
    """Returns False if it couldn't be done, so Spooky can say so."""
    logger.info("Quick action: %s", quick_action.kind)
    if quick_action.kind == OPEN_URL:
        return webbrowser.open(quick_action.target)
    if sys.platform != "win32":
        return False
    if quick_action.kind == OPEN_SETTINGS:
        os.startfile(f"ms-settings:{quick_action.target}")
        return True
    if quick_action.kind == OPEN_APP:
        store_app_link = STORE_APP_LINKS.get(quick_action.target.lower())
        shortcut = None if store_app_link else find_start_menu_shortcut(quick_action.target, _start_menu_folders())
        if store_app_link is None and shortcut is None:
            logger.info("Quick action: no Start menu shortcut matched")
            return False
        os.startfile(store_app_link or shortcut)
        return True
    virtual_key = VIRTUAL_KEYS_BY_TARGET[quick_action.kind][quick_action.target]
    press_count = VOLUME_KEY_PRESSES if quick_action.kind == VOLUME and quick_action.target != "mute" else 1
    for _ in range(press_count):
        ctypes.windll.user32.keybd_event(virtual_key, 0, 0, 0)
        ctypes.windll.user32.keybd_event(virtual_key, 0, KEYEVENTF_KEYUP, 0)
    return True
