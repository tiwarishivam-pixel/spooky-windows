"""
Puts text into whatever app the user is in, for dictation and "write it for me".

Real keystrokes (SendInput with Unicode characters, no keyboard layout involved) only
go into a confirmed text field. With no field in focus, keys can fire an app's
shortcuts (in Gmail, "e" archives a message), and a typed newline can press Send in a
chat app. So multi-line text and anything uncertain goes by clipboard paste instead,
which does nothing where there is no field. If the field isn't confirmed the text stays
on the clipboard, so the user can still paste it by hand; otherwise the clipboard goes
back to what it held.

Terminals are the exception: pasting several lines there would run them, so line
breaks become spaces, and Enter is never pressed anywhere.
"""

import ctypes
import logging
import re
import sys
import time
from ctypes import wintypes

from PySide6.QtCore import QMimeData, QObject, QTimer
from PySide6.QtGui import QGuiApplication

logger = logging.getLogger(__name__)

TERMINAL_PROCESS_NAMES = {"windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe", "wezterm-gui.exe", "alacritty.exe", "mintty.exe"}

# Where a focused document really is the page being typed on.
EDITOR_PROCESS_NAMES = {"winword.exe", "notepad.exe", "wordpad.exe", "onenote.exe", "outlook.exe", "write.exe"}

# Too long to type at a sensible speed; pasting is instant.
MAXIMUM_CHARACTERS_TO_TYPE = 1500
# Sent in small batches with a pause, because Electron apps drop characters from a big burst.
TYPING_BATCH_CHARACTERS = 40
TYPING_BATCH_PAUSE_SECONDS = 0.004
# Long enough for the app to read the clipboard before it is put back.
CLIPBOARD_RESTORE_DELAY_MILLISECONDS = 600
MODIFIERS_RELEASED_TIMEOUT_SECONDS = 1.5

# Asks Windows clipboard history and cooperating clipboard managers to skip our text.
EXCLUDE_FROM_CLIPBOARD_HISTORY_FORMAT = 'application/x-qt-windows-mime;value="ExcludeClipboardContentFromMonitorProcessing"'

# UI Automation: the control types a person types into, and "this one accepts text".
UIA_EDIT_CONTROL_TYPE_ID = 50004
UIA_DOCUMENT_CONTROL_TYPE_ID = 50030
UIA_CONTROL_TYPE_PROPERTY_ID = 30003
UIA_IS_VALUE_PATTERN_AVAILABLE_PROPERTY_ID = 30043
UIA_VALUE_IS_READ_ONLY_PROPERTY_ID = 30046

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_CONTROL = 0x11
VK_V = 0x56
# Shift, ctrl, alt, left win, right win: still held, they would turn typed letters into shortcuts.
MODIFIER_VIRTUAL_KEYS = (0x10, 0x11, 0x12, 0x5B, 0x5C)


class _KeyboardInput(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _InputUnion(ctypes.Union):
    # The union's size has to match the largest member (the mouse one), or SendInput rejects the array.
    _fields_ = [("keyboard", _KeyboardInput), ("padding", ctypes.c_byte * 32)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _InputUnion)]


def tidy_text_for_target(text: str, is_terminal: bool) -> str:
    text = text.strip()
    if is_terminal:
        return re.sub(r"\s*\n\s*", " ", text)
    return text


def has_emoji_range_characters(text: str) -> bool:
    # These go as two key events, and apps don't always keep them together: on a Qt text box
    # the emoji landed at the start of the text.
    return any(ord(character) > 0xFFFF for character in text)


def should_type_rather_than_paste(text: str, is_text_field_focused: bool | None, is_terminal: bool) -> bool:
    if has_emoji_range_characters(text):
        return False
    if is_terminal:
        return True  # Line breaks are gone by now, and Ctrl + V isn't paste in every console.
    return is_text_field_focused is True and "\n" not in text and len(text) <= MAXIMUM_CHARACTERS_TO_TYPE


def utf16_code_units(text: str) -> list[int]:
    """Characters beyond the basic plane (emoji) are two units, and Windows wants them separately."""
    encoded_text = text.encode("utf-16-le")
    return [int.from_bytes(encoded_text[index : index + 2], "little") for index in range(0, len(encoded_text), 2)]


def type_text(text: str) -> bool:
    """Types into whatever has focus. False if Windows refused, which usually means the app runs as administrator."""
    code_units = utf16_code_units(text)
    for batch_start in range(0, len(code_units), TYPING_BATCH_CHARACTERS):
        batch = code_units[batch_start : batch_start + TYPING_BATCH_CHARACTERS]
        inputs = (_Input * (len(batch) * 2))()
        for index, code_unit in enumerate(batch):
            for event_offset, event_flags in enumerate((KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)):
                event = inputs[index * 2 + event_offset]
                event.type = INPUT_KEYBOARD
                event.union.keyboard.wScan = code_unit
                event.union.keyboard.dwFlags = event_flags
        if ctypes.windll.user32.SendInput(len(inputs), inputs, ctypes.sizeof(_Input)) != len(inputs):
            logger.warning("Typing was refused (the app may be running as administrator)")
            return False
        time.sleep(TYPING_BATCH_PAUSE_SECONDS)
    return True


def press_paste_keys() -> bool:
    key_events = ((VK_CONTROL, 0), (VK_V, 0), (VK_V, KEYEVENTF_KEYUP), (VK_CONTROL, KEYEVENTF_KEYUP))
    inputs = (_Input * len(key_events))()
    for event, (virtual_key, event_flags) in zip(inputs, key_events):
        event.type = INPUT_KEYBOARD
        event.union.keyboard.wVk = virtual_key
        event.union.keyboard.dwFlags = event_flags
    return ctypes.windll.user32.SendInput(len(inputs), inputs, ctypes.sizeof(_Input)) == len(inputs)


def wait_for_modifier_keys_released() -> bool:
    if sys.platform != "win32":
        return True
    deadline = time.monotonic() + MODIFIERS_RELEASED_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if not any(ctypes.windll.user32.GetAsyncKeyState(virtual_key) & 0x8000 for virtual_key in MODIFIER_VIRTUAL_KEYS):
            return True
        time.sleep(0.02)
    return False


def is_text_field_focused(process_name: str) -> bool | None:
    """
    True or False from the app itself; None if it can't say. Safe from any thread.

    Strict on purpose, since True means real keystrokes. A whole web page or Electron
    window reports as a document too, where keys would fire the page's shortcuts, so a
    document only counts in apps known to be editors. Other kinds of control can claim
    a writable value (a Qt button does), so those don't count at all.
    """
    try:
        import comtypes

        from spooky.screen.ui_automation_lookup import _create_automation

        comtypes.CoInitialize()
        try:
            focused_element = _create_automation().GetFocusedElement()
            control_type = focused_element.GetCurrentPropertyValue(UIA_CONTROL_TYPE_PROPERTY_ID)
            if control_type == UIA_EDIT_CONTROL_TYPE_ID:
                is_read_only = focused_element.GetCurrentPropertyValue(
                    UIA_IS_VALUE_PATTERN_AVAILABLE_PROPERTY_ID
                ) and focused_element.GetCurrentPropertyValue(UIA_VALUE_IS_READ_ONLY_PROPERTY_ID)
                return not is_read_only
            if control_type == UIA_DOCUMENT_CONTROL_TYPE_ID:
                return process_name.lower() in EDITOR_PROCESS_NAMES
            return False
        finally:
            comtypes.CoUninitialize()
    except Exception as error:
        logger.debug("Couldn't tell what has focus (%s)", type(error).__name__)
        return None


class ClipboardPaster(QObject):
    """Pastes through the clipboard. Main thread only: Qt's clipboard must be used from there."""

    def __init__(self) -> None:
        super().__init__()
        self.saved_clipboard_contents: QMimeData | None = None
        self.restore_timer = QTimer(self)
        self.restore_timer.setSingleShot(True)
        self.restore_timer.timeout.connect(self._restore_clipboard)

    def put_on_clipboard(self, text: str) -> None:
        mime_data = QMimeData()
        mime_data.setText(text)
        QGuiApplication.clipboard().setMimeData(mime_data)

    def paste(self, text: str, keep_on_clipboard: bool) -> bool:
        clipboard = QGuiApplication.clipboard()
        if self.saved_clipboard_contents is None and not keep_on_clipboard:
            self.saved_clipboard_contents = _copy_mime_data(clipboard.mimeData())
        mime_data = QMimeData()
        mime_data.setText(text)
        mime_data.setData(EXCLUDE_FROM_CLIPBOARD_HISTORY_FORMAT, b"")
        clipboard.setMimeData(mime_data)
        was_sent = press_paste_keys()
        if keep_on_clipboard:
            self.saved_clipboard_contents = None
        else:
            self.restore_timer.start(CLIPBOARD_RESTORE_DELAY_MILLISECONDS)
        return was_sent

    def _restore_clipboard(self) -> None:
        if self.saved_clipboard_contents is not None:
            QGuiApplication.clipboard().setMimeData(self.saved_clipboard_contents)
            self.saved_clipboard_contents = None


def _copy_mime_data(mime_data: QMimeData | None) -> QMimeData:
    # The clipboard's own object stops being valid as soon as anything else is copied.
    copied_mime_data = QMimeData()
    if mime_data is not None:
        for mime_format in mime_data.formats():
            copied_mime_data.setData(mime_format, mime_data.data(mime_format))
    return copied_mime_data
