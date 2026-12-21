"""
Notices the user's clicks (and the Enter key) while a walkthrough waits for
them, so Spooky can move on the moment they do the step.

pynput installs low-level mouse and keyboard hooks that see input in every
app without blocking or changing it, the same way the push-to-talk shortcut
is heard. Qt makes the process per-monitor DPI aware, so click positions
arrive in Windows physical pixels, as UI Automation expects.

The hooks only run during a walkthrough. Callbacks come on pynput's thread:
hand them to the main thread.
"""

import logging
from typing import Callable

from pynput import keyboard, mouse

logger = logging.getLogger(__name__)


class ClickWatcher:
    def __init__(
        self, on_left_click: Callable[[int, int], None], on_enter_key: Callable[[], None],
        on_escape_key: Callable[[], None],
    ) -> None:
        self.on_left_click = on_left_click
        self.on_enter_key = on_enter_key
        self.on_escape_key = on_escape_key
        self.mouse_listener: mouse.Listener | None = None
        self.keyboard_listener: keyboard.Listener | None = None

    @property
    def is_watching(self) -> bool:
        return self.mouse_listener is not None

    def start(self) -> None:
        if self.mouse_listener is not None:
            return
        self.mouse_listener = mouse.Listener(on_click=self._handle_click)
        self.mouse_listener.daemon = True
        self.mouse_listener.start()
        self.keyboard_listener = keyboard.Listener(on_press=self._handle_key_press)
        self.keyboard_listener.daemon = True
        self.keyboard_listener.start()
        logger.info("Walkthrough: watching for the user's clicks")

    def stop(self) -> None:
        for listener in (self.mouse_listener, self.keyboard_listener):
            if listener is not None:
                listener.stop()
        self.mouse_listener = None
        self.keyboard_listener = None

    def _handle_click(self, physical_x, physical_y, button, is_pressed) -> None:
        # The press is what counts: by the release, the app may already be changing.
        if is_pressed and button == mouse.Button.left:
            self.on_left_click(int(physical_x), int(physical_y))

    def _handle_key_press(self, pressed_key) -> None:
        if pressed_key == keyboard.Key.enter:
            self.on_enter_key()
        elif pressed_key == keyboard.Key.esc:
            self.on_escape_key()
