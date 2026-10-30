"""
Keeps Spooky's overlays on the very top layer of the screen, and out of screenshots.

Windows puts all "always on top" windows in one band, ordered by which was
raised last. The taskbar is in that band too and raises itself whenever it is
touched, so without help the buddy flies *behind* the taskbar when it points
at the clock or a taskbar icon. TopLayerKeeper re-raises Spooky's visible
overlays every few hundred milliseconds, without activating them or taking
focus, so they always win.
"""

import ctypes
import logging
import sys

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QWidget

logger = logging.getLogger(__name__)

# SetWindowDisplayAffinity flag that hides a window from screenshots and screen
# recording (Windows 10 2004+). Keeps Spooky's overlays out of what Claude sees.
WINDOWS_DISPLAY_AFFINITY_EXCLUDE_FROM_CAPTURE = 0x00000011

TOPMOST_WINDOW_HANDLE = -1
SET_WINDOW_POSITION_KEEP_SIZE = 0x0001
SET_WINDOW_POSITION_KEEP_POSITION = 0x0002
SET_WINDOW_POSITION_DONT_ACTIVATE = 0x0010
SET_WINDOW_POSITION_LEAVE_OWNER_ORDER = 0x0200
SET_WINDOW_POSITION_NO_CHANGING_MESSAGE = 0x0400
RAISE_WITHOUT_ACTIVATING_FLAGS = (
    SET_WINDOW_POSITION_KEEP_SIZE
    | SET_WINDOW_POSITION_KEEP_POSITION
    | SET_WINDOW_POSITION_DONT_ACTIVATE
    | SET_WINDOW_POSITION_LEAVE_OWNER_ORDER
    | SET_WINDOW_POSITION_NO_CHANGING_MESSAGE
)

RAISE_INTERVAL_MILLISECONDS = 300


def exclude_from_screen_capture(widget: QWidget) -> bool:
    """Hides the window from screenshots and recordings. Returns True when Windows accepted it."""
    if sys.platform != "win32":
        return False
    return bool(ctypes.windll.user32.SetWindowDisplayAffinity(int(widget.winId()), WINDOWS_DISPLAY_AFFINITY_EXCLUDE_FROM_CAPTURE))


def foreground_window_handle() -> int:
    if sys.platform != "win32":
        return 0
    return int(ctypes.windll.user32.GetForegroundWindow() or 0)


def take_foreground(widget: QWidget) -> None:
    """
    Gives the window the keyboard. Windows refuses SetForegroundWindow to a background
    app (it only flashes the taskbar), and Spooky always is one when its global shortcut
    fires, so this joins the foreground window's input queue for the moment it takes.
    """
    widget.raise_()
    widget.activateWindow()
    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    window_handle = int(widget.winId())
    foreground_thread = user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None)
    our_thread = ctypes.windll.kernel32.GetCurrentThreadId()
    is_attached = foreground_thread != 0 and foreground_thread != our_thread and bool(
        user32.AttachThreadInput(our_thread, foreground_thread, True)
    )
    try:
        user32.BringWindowToTop(window_handle)
        user32.SetForegroundWindow(window_handle)
    finally:
        if is_attached:
            user32.AttachThreadInput(our_thread, foreground_thread, False)


def give_foreground_to(window_handle: int) -> None:
    """Hands the keyboard back to the app the user was in. Allowed because Spooky has the foreground now."""
    if sys.platform == "win32":
        ctypes.windll.user32.SetForegroundWindow(window_handle)


def raise_to_top_layer(widget: QWidget) -> None:
    """Puts the window above every other always-on-top window, the taskbar included, without activating it."""
    if sys.platform != "win32":
        return
    ctypes.windll.user32.SetWindowPos(
        int(widget.winId()), TOPMOST_WINDOW_HANDLE, 0, 0, 0, 0, RAISE_WITHOUT_ACTIVATING_FLAGS
    )


class TopLayerKeeper(QObject):
    """Main thread only. Overlays registered later end up above ones registered earlier."""

    def __init__(self) -> None:
        super().__init__()
        self.kept_widgets: list[QWidget] = []
        self.raise_timer = QTimer(self)
        self.raise_timer.setInterval(RAISE_INTERVAL_MILLISECONDS)
        self.raise_timer.timeout.connect(self.raise_visible_widgets)

    def keep_on_top(self, widget: QWidget) -> None:
        """Registers an overlay. Register the one that must be uppermost (the buddy) last."""
        self.kept_widgets.append(widget)
        self.raise_timer.start()

    def keep_below_the_others(self, widget: QWidget) -> None:
        """Registers an overlay that should sit under the ones already registered (drawing canvases)."""
        self.kept_widgets.insert(0, widget)
        self.raise_timer.start()

    def raise_visible_widgets(self) -> None:
        # In list order, so the last one raised (the buddy) ends up on top.
        for widget in self.kept_widgets:
            if widget.isVisible():
                raise_to_top_layer(widget)
