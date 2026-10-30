"""
Runs Claude's computer-use actions (the computer_toolset_20260801 members) on the
user's real screen: mouse moves and clicks, keys, typing, scrolling, screenshots.

Claude works in the pixel space of the screenshots it was given, so every coordinate
is mapped back to the real screen here. The mapping and key parsing are plain
functions; only the small bottom layer touches Windows.
"""

import ctypes
import logging
import time
from ctypes import wintypes

from spooky.actions.text_insertion import INPUT_KEYBOARD, KEYEVENTF_KEYUP, _Input, type_text

logger = logging.getLogger(__name__)

INPUT_MOUSE = 0
MOUSE_EVENT_FLAGS = {
    "left": (0x0002, 0x0004),
    "right": (0x0008, 0x0010),
    "middle": (0x0020, 0x0040),
}
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
WHEEL_DELTA = 120
# Slow apps need a moment after each action before the next one means anything.
PAUSE_AFTER_ACTION_SECONDS = 0.4
MAXIMUM_WAIT_SECONDS = 10.0
MAXIMUM_KEY_REPEATS = 25

VIRTUAL_KEYS_BY_NAME = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "super": 0x5B, "win": 0x5B, "cmd": 0x5B, "meta": 0x5B,
    "return": 0x0D, "enter": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "space": 0x20, "home": 0x24, "end": 0x23, "pageup": 0x21, "page_up": 0x21, "prior": 0x21, "pagedown": 0x22, "page_down": 0x22, "next": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "insert": 0x2D, "capslock": 0x14,
    "minus": 0xBD, "plus": 0xBB, "equal": 0xBB, "comma": 0xBC, "period": 0xBE, "slash": 0xBF, "semicolon": 0xBA,
}
VIRTUAL_KEYS_BY_NAME.update({f"f{number}": 0x6F + number for number in range(1, 13)})


class ComputerActionError(Exception):
    pass


def parse_key_combination(key_text: str) -> list[int]:
    """'ctrl+s' to its virtual keys, modifiers first. Raises for a key it doesn't know."""
    virtual_keys = []
    for key_name in key_text.strip().split("+"):
        lowercase_name = key_name.strip().lower()
        if lowercase_name in VIRTUAL_KEYS_BY_NAME:
            virtual_keys.append(VIRTUAL_KEYS_BY_NAME[lowercase_name])
        elif len(lowercase_name) == 1 and (lowercase_name.isascii() and lowercase_name.isalnum()):
            virtual_keys.append(ord(lowercase_name.upper()))
        else:
            raise ComputerActionError(f"Unknown key: {key_name!r}")
    return virtual_keys


def screenshot_to_screen_point(coordinate, screen_capture) -> tuple[int, int]:
    """Screenshot pixels to Windows physical pixels, refusing anything outside the screenshot."""
    x, y = coordinate
    if not (0 <= x < screen_capture.screenshot_width_in_pixels and 0 <= y < screen_capture.screenshot_height_in_pixels):
        raise ComputerActionError(f"Coordinate {coordinate} is outside the screenshot")
    geometry = screen_capture.screen_geometry
    logical_x = geometry.x() + x * geometry.width() / screen_capture.screenshot_width_in_pixels
    logical_y = geometry.y() + y * geometry.height() / screen_capture.screenshot_height_in_pixels
    from PySide6.QtCore import QPointF

    physical_x, physical_y = screen_capture.logical_to_physical(QPointF(logical_x, logical_y))
    return round(physical_x), round(physical_y)


def _send_key(virtual_key: int, is_release: bool) -> None:
    event = _Input()
    event.type = INPUT_KEYBOARD
    event.union.keyboard.wVk = virtual_key
    event.union.keyboard.dwFlags = KEYEVENTF_KEYUP if is_release else 0
    ctypes.windll.user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_Input))


def press_key_combination(virtual_keys: list[int]) -> None:
    for virtual_key in virtual_keys:
        _send_key(virtual_key, is_release=False)
    for virtual_key in reversed(virtual_keys):
        _send_key(virtual_key, is_release=True)


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


def _send_mouse_event(event_flags: int, mouse_data: int = 0) -> None:
    event = _Input()
    event.type = INPUT_MOUSE
    mouse_event = _MouseInput.from_buffer(event.union)
    mouse_event.dwFlags = event_flags
    mouse_event.mouseData = ctypes.c_uint32(mouse_data).value
    ctypes.windll.user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(_Input))


def read_cursor_position() -> tuple[int, int]:
    point = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


class DesktopDriver:
    """
    Carries out one action at a time. capture_screen() returns a fresh ScreenCapture,
    and on_cursor_moved tells the session where Spooky itself put the cursor, so that
    any other movement can be recognised as the user taking back control.
    """

    def __init__(self, capture_screen, on_cursor_moved) -> None:
        self.capture_screen = capture_screen
        self.on_cursor_moved = on_cursor_moved
        self.latest_screen_capture = None

    def _move_cursor(self, coordinate) -> None:
        if self.latest_screen_capture is None:
            raise ComputerActionError("Take a screenshot first")
        physical_x, physical_y = screenshot_to_screen_point(coordinate, self.latest_screen_capture)
        self.on_cursor_moved(physical_x, physical_y)
        ctypes.windll.user32.SetCursorPos(physical_x, physical_y)

    def _click(self, button: str, click_count: int, tool_input: dict) -> None:
        if tool_input.get("coordinate") is not None:
            self._move_cursor(tool_input["coordinate"])
            time.sleep(0.05)
        modifier_keys = parse_key_combination(tool_input["text"]) if tool_input.get("text") else []
        press_flag, release_flag = MOUSE_EVENT_FLAGS[button]
        for virtual_key in modifier_keys:
            _send_key(virtual_key, is_release=False)
        for _ in range(click_count):
            _send_mouse_event(press_flag)
            _send_mouse_event(release_flag)
        for virtual_key in reversed(modifier_keys):
            _send_key(virtual_key, is_release=True)

    def run_action(self, action_name: str, tool_input: dict):
        """Returns a ScreenCapture for screenshot, otherwise text for the tool result."""
        if action_name == "screenshot":
            self.latest_screen_capture = self.capture_screen()
            return self.latest_screen_capture
        if action_name in ("left_click", "right_click", "middle_click"):
            self._click(action_name.split("_")[0], 1, tool_input)
        elif action_name == "double_click":
            self._click("left", 2, tool_input)
        elif action_name == "triple_click":
            self._click("left", 3, tool_input)
        elif action_name == "mouse_move":
            self._move_cursor(tool_input["coordinate"])
        elif action_name == "left_click_drag":
            self._move_cursor(tool_input["start_coordinate"])
            time.sleep(0.05)
            _send_mouse_event(MOUSE_EVENT_FLAGS["left"][0])
            time.sleep(0.1)
            self._move_cursor(tool_input["coordinate"])
            time.sleep(0.1)
            _send_mouse_event(MOUSE_EVENT_FLAGS["left"][1])
        elif action_name == "left_mouse_down":
            _send_mouse_event(MOUSE_EVENT_FLAGS["left"][0])
        elif action_name == "left_mouse_up":
            _send_mouse_event(MOUSE_EVENT_FLAGS["left"][1])
        elif action_name == "cursor_position":
            return "X=%d, Y=%d" % self._cursor_in_screenshot_pixels()
        elif action_name == "scroll":
            self._scroll(tool_input)
        elif action_name == "type":
            if not type_text(tool_input["text"]):
                raise ComputerActionError("Windows refused the typing; the app may be running as administrator")
        elif action_name == "key":
            virtual_keys = parse_key_combination(tool_input["text"])
            for _ in range(min(int(tool_input.get("repeat", 1)), MAXIMUM_KEY_REPEATS)):
                press_key_combination(virtual_keys)
        elif action_name == "hold_key":
            virtual_keys = parse_key_combination(tool_input["text"])
            for virtual_key in virtual_keys:
                _send_key(virtual_key, is_release=False)
            time.sleep(min(float(tool_input.get("duration", 0)), MAXIMUM_WAIT_SECONDS))
            for virtual_key in reversed(virtual_keys):
                _send_key(virtual_key, is_release=True)
        elif action_name == "wait":
            time.sleep(min(float(tool_input.get("duration", 0)), MAXIMUM_WAIT_SECONDS))
        else:
            # zoom needs its own crop; it's turned off in the session's tool settings.
            raise ComputerActionError(f"Not available: {action_name}")
        time.sleep(PAUSE_AFTER_ACTION_SECONDS)
        return "OK"

    def _scroll(self, tool_input: dict) -> None:
        if tool_input.get("coordinate") is not None:
            self._move_cursor(tool_input["coordinate"])
        direction = tool_input.get("scroll_direction", "down")
        amount = min(int(tool_input.get("scroll_amount", 3)), 30)
        modifier_keys = parse_key_combination(tool_input["text"]) if tool_input.get("text") else []
        for virtual_key in modifier_keys:
            _send_key(virtual_key, is_release=False)
        if direction in ("up", "down"):
            _send_mouse_event(MOUSEEVENTF_WHEEL, WHEEL_DELTA * amount * (1 if direction == "up" else -1))
        else:
            _send_mouse_event(MOUSEEVENTF_HWHEEL, WHEEL_DELTA * amount * (1 if direction == "right" else -1))
        for virtual_key in reversed(modifier_keys):
            _send_key(virtual_key, is_release=True)

    def _cursor_in_screenshot_pixels(self) -> tuple[int, int]:
        capture = self.latest_screen_capture
        if capture is None:
            raise ComputerActionError("Take a screenshot first")
        physical_x, physical_y = read_cursor_position()
        logical_point = capture.physical_to_logical(physical_x, physical_y)
        geometry = capture.screen_geometry
        return (
            round((logical_point.x() - geometry.x()) * capture.screenshot_width_in_pixels / geometry.width()),
            round((logical_point.y() - geometry.y()) * capture.screenshot_height_in_pixels / geometry.height()),
        )
