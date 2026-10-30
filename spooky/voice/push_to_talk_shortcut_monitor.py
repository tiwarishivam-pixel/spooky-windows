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

The same hook also spots ctrl tapped on its own: three times in a row turns
hands-free mode on or off (HeyClicky: "press Control three times"), twice opens
the box for typing a question (HeyClicky's double tap). Two taps could still
become three, so a double tap only counts once a moment has passed with no third.
"""

import enum
import logging
import threading
import time
from typing import Callable

from pynput import keyboard

logger = logging.getLogger(__name__)

PYNPUT_KEYS_BY_MODIFIER_NAME = {
    "ctrl": {keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r},
    "alt": {keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr},
    "shift": {keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r},
    "win": {keyboard.Key.cmd, keyboard.Key.cmd_l, keyboard.Key.cmd_r},
}


# A tap is a quick press and release; three taps must follow each other closely.
MAXIMUM_TAP_HOLD_SECONDS = 0.35
MAXIMUM_SECONDS_BETWEEN_TAPS = 0.5
TAPS_TO_TOGGLE = 3
# A double tap has to be quicker than the three-tap rhythm allows, so two stray taps don't open a box.
MAXIMUM_SECONDS_BETWEEN_DOUBLE_TAP_RELEASES = 0.5
# How long to wait for a third tap before a double tap counts.
DOUBLE_TAP_SETTLE_SECONDS = 0.3


class ShortcutTransition(enum.Enum):
    PRESSED = "pressed"
    RELEASED = "released"
    CANCELLED = "cancelled"


class TripleTapDetector:
    """
    Counts quick taps of one key with nothing else pressed in between, so
    ctrl + C, ctrl + scroll-style holds and the push-to-talk combo never count
    (HeyClicky had to fix exactly that). Pure logic: times are passed in.
    """

    def __init__(self) -> None:
        self.tap_key_press_time: float | None = None
        self.tap_release_times: list[float] = []

    def handle_tap_key_pressed(self, current_time: float) -> None:
        # Holding a key repeats its press event; only the first one starts a tap.
        if self.tap_key_press_time is None:
            self.tap_key_press_time = current_time

    def handle_tap_key_released(self, current_time: float) -> bool:
        """Returns True when this release completes the third tap."""
        if self.tap_key_press_time is None:
            return False
        held_seconds = current_time - self.tap_key_press_time
        self.tap_key_press_time = None
        if held_seconds > MAXIMUM_TAP_HOLD_SECONDS:
            self.tap_release_times = []
            return False
        if self.tap_release_times and current_time - self.tap_release_times[-1] > MAXIMUM_SECONDS_BETWEEN_TAPS + MAXIMUM_TAP_HOLD_SECONDS:
            self.tap_release_times = []
        self.tap_release_times.append(current_time)
        if len(self.tap_release_times) >= TAPS_TO_TOGGLE:
            self.tap_release_times = []
            return True
        return False

    def handle_other_key_pressed(self) -> None:
        self.tap_key_press_time = None
        self.tap_release_times = []

    @property
    def last_release_time_if_two_taps(self) -> float | None:
        """Set while exactly two taps have been seen, so the caller can wait to see if a third comes."""
        return self.tap_release_times[-1] if len(self.tap_release_times) == 2 else None

    def take_settled_double_tap(self, release_time_of_second_tap: float) -> bool:
        """Returns True if those two taps are still all there is: no third tap, no other key."""
        if self.tap_key_press_time is not None or self.last_release_time_if_two_taps != release_time_of_second_tap:
            return False
        first_release_time, second_release_time = self.tap_release_times
        self.tap_release_times = []
        return second_release_time - first_release_time <= MAXIMUM_SECONDS_BETWEEN_DOUBLE_TAP_RELEASES


class PushToTalkShortcutMonitor:
    def __init__(
        self,
        modifier_key_names: tuple[str, ...],
        on_shortcut_transition: Callable[[ShortcutTransition], None],
        on_triple_control_tap: Callable[[], None] | None = None,
        on_double_control_tap: Callable[[], None] | None = None,
    ) -> None:
        self.modifier_key_names = modifier_key_names
        self.on_shortcut_transition = on_shortcut_transition
        self.on_triple_control_tap = on_triple_control_tap
        self.on_double_control_tap = on_double_control_tap
        self.held_modifier_names: set[str] = set()
        self.is_shortcut_active = False
        self.triple_tap_detector = TripleTapDetector()
        self.state_lock = threading.Lock()
        self.keyboard_listener: keyboard.Listener | None = None

    def set_modifier_key_names(self, modifier_key_names: tuple[str, ...]) -> None:
        with self.state_lock:
            self.modifier_key_names = modifier_key_names
            self.held_modifier_names = set()
            self.is_shortcut_active = False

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
            # alt held first, then ctrl, is the push-to-talk combo, not a tap.
            if modifier_name == "ctrl" and not (self.held_modifier_names - {"ctrl"}):
                self.triple_tap_detector.handle_tap_key_pressed(time.monotonic())
            else:
                self.triple_tap_detector.handle_other_key_pressed()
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
        was_triple_tap = False
        release_time_of_second_tap = None
        with self.state_lock:
            modifier_name = self._modifier_name_for_key(released_key)
            if modifier_name == "ctrl":
                was_triple_tap = self.triple_tap_detector.handle_tap_key_released(time.monotonic())
                release_time_of_second_tap = self.triple_tap_detector.last_release_time_if_two_taps
            if modifier_name is not None:
                self.held_modifier_names.discard(modifier_name)
                if self.is_shortcut_active and modifier_name in self.modifier_key_names:
                    self.is_shortcut_active = False
                    transition_to_emit = ShortcutTransition.RELEASED

        if transition_to_emit is not None:
            self.on_shortcut_transition(transition_to_emit)
        if was_triple_tap and self.on_triple_control_tap is not None:
            self.on_triple_control_tap()
        if release_time_of_second_tap is not None and self.on_double_control_tap is not None:
            # Never wait inside the hook: Windows drops a low-level hook that answers too slowly.
            settle_timer = threading.Timer(DOUBLE_TAP_SETTLE_SECONDS, self._check_double_tap, args=(release_time_of_second_tap,))
            settle_timer.daemon = True
            settle_timer.start()

    def _check_double_tap(self, release_time_of_second_tap: float) -> None:
        with self.state_lock:
            is_double_tap = self.triple_tap_detector.take_settled_double_tap(release_time_of_second_tap)
        if is_double_tap:
            self.on_double_control_tap()
