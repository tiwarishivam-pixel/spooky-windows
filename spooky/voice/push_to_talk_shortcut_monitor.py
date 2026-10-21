"""
System-wide push-to-talk shortcut. Port of GlobalPushToTalkShortcutMonitor.swift.

macOS used a listen-only CGEvent tap for ctrl + option. On Windows, pynput
installs a low-level keyboard hook that sees key presses in every app
without blocking them. Default shortcut: ctrl + alt.

Transitions:
  PRESSED   - every key in the shortcut is now held
  RELEASED  - one of them was let go: send what was said
  CANCELLED - another key was pressed while holding (for example
              ctrl + alt + T): that is someone else's shortcut, so stop
              listening and send nothing
"""

import enum
import logging
import threading
from typing import Callable

from pynput import keyboard

logger = logging.getLogger(__name__)

PYNPUT_KEYS_BY_MODIFIER_NAME = {
    "ctrl": {keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r},
    "alt": {keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr},
    "shift": {keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r},
    "win": {keyboard.Key.cmd, keyboard.Key.cmd_l, keyboard.Key.cmd_r},
}


class ShortcutTransition(enum.Enum):
    PRESSED = "pressed"
    RELEASED = "released"
    CANCELLED = "cancelled"


class PushToTalkShortcutMonitor:
    def __init__(
        self,
        modifier_key_names: tuple[str, ...],
        on_shortcut_transition: Callable[[ShortcutTransition], None],
    ) -> None:
        self.modifier_key_names = modifier_key_names
        self.on_shortcut_transition = on_shortcut_transition
        self.held_modifier_names: set[str] = set()
        self.is_shortcut_active = False
        self.state_lock = threading.Lock()
        self.keyboard_listener: keyboard.Listener | None = None

    def start(self) -> None:
        if self.keyboard_listener is not None:
            return
        self.keyboard_listener = keyboard.Listener(
            on_press=self._handle_key_press, on_release=self._handle_key_release
        )
        self.keyboard_listener.daemon = True
        self.keyboard_listener.start()
        logger.info("Push-to-talk shortcut listening for %s", " + ".join(self.modifier_key_names))

    def stop(self) -> None:
        if self.keyboard_listener is not None:
            self.keyboard_listener.stop()
            self.keyboard_listener = None

    def _modifier_name_for_key(self, pressed_key) -> str | None:
        for modifier_name, matching_keys in PYNPUT_KEYS_BY_MODIFIER_NAME.items():
            if pressed_key in matching_keys:
                return modifier_name
        return None

    def _handle_key_press(self, pressed_key) -> None:
        transition_to_emit = None
        with self.state_lock:
            modifier_name = self._modifier_name_for_key(pressed_key)
            if modifier_name is None or modifier_name not in self.modifier_key_names:
                if self.is_shortcut_active:
                    self.is_shortcut_active = False
                    transition_to_emit = ShortcutTransition.CANCELLED
            else:
                self.held_modifier_names.add(modifier_name)
                all_shortcut_keys_held = all(
                    name in self.held_modifier_names for name in self.modifier_key_names
                )
                if all_shortcut_keys_held and not self.is_shortcut_active:
                    self.is_shortcut_active = True
                    transition_to_emit = ShortcutTransition.PRESSED

        if transition_to_emit is not None:
            self.on_shortcut_transition(transition_to_emit)

    def _handle_key_release(self, released_key) -> None:
        transition_to_emit = None
        with self.state_lock:
            modifier_name = self._modifier_name_for_key(released_key)
            if modifier_name is not None:
                self.held_modifier_names.discard(modifier_name)
                if self.is_shortcut_active and modifier_name in self.modifier_key_names:
                    self.is_shortcut_active = False
                    transition_to_emit = ShortcutTransition.RELEASED

        if transition_to_emit is not None:
            self.on_shortcut_transition(transition_to_emit)
