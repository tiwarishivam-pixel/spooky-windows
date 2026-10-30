"""
The hands-on first-run tour, replacing the Mac video the original played
(HeyClicky's is about two minutes of doing). Each step asks the user to try
something real, and moves on once Spooky has finished answering. Nobody gets stuck:
the card always has Next and Skip, and any question counts for any step.

Plain logic with its outputs passed in, so it can be tested without windows or voices.
"""

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class TourStep:
    # {shortcut} becomes the current talk shortcut.
    card_text: str
    spoken_line: str


TOUR_STEPS = (
    TourStep(
        "Hold {shortcut} and say hello.",
        "hey, i'm spooky. i can see your screen and talk you through anything on it. to talk to me, hold {shortcut}, say hi, and let go.",
    ),
    TourStep(
        "Hold {shortcut} and ask me to explain something you can see.",
        "nice to meet you. now ask me to explain something on your screen, and watch what i do.",
    ),
    TourStep(
        "Hold {shortcut}, circle something with your mouse, and ask \"what's this?\"",
        "i can draw, and so can you. hold the keys, circle something with your mouse, and ask what it is.",
    ),
    TourStep(
        "Tap ctrl twice and type a question.",
        "somewhere you can't talk? tap ctrl twice and type your question instead.",
    ),
    TourStep(
        "Click in any text box, hold ctrl + win, and say a sentence.",
        "i can type for you too. click in any text box, hold control and windows, say a sentence, and let go.",
    ),
    TourStep(
        "Tap ctrl 3 times to turn on hands-free, then say \"hey spooky\" and ask something.",
        "last one. tap ctrl three times to turn on hands-free. then you don't need any keys: say hey spooky, and ask me something.",
    ),
)
TOUR_FINISHED_LINE = (
    "that's the tour. one more thing: ask me how to do something in any app, and i'll walk you through it click by click. "
    "the settings are behind my icon in the system tray."
)


class OnboardingTour:
    def __init__(
        self,
        get_shortcut_text: Callable[[], str],
        show_step: Callable[[int, int, str], None],
        hide_card: Callable[[], None],
        say_line: Callable[[str], None],
    ) -> None:
        self.get_shortcut_text = get_shortcut_text
        self.show_step = show_step
        self.hide_card = hide_card
        self.say_line = say_line
        self.current_step_index: int | None = None

    @property
    def is_active(self) -> bool:
        return self.current_step_index is not None

    def start(self) -> None:
        self.current_step_index = 0
        self._enter_current_step()

    def handle_answer_finished(self) -> None:
        """Spooky has finished answering whatever the user asked: they've done this step."""
        if self.is_active:
            self.go_to_next_step()

    def go_to_next_step(self) -> None:
        if not self.is_active:
            return
        self.current_step_index += 1
        if self.current_step_index >= len(TOUR_STEPS):
            self.current_step_index = None
            self.hide_card()
            self.say_line(TOUR_FINISHED_LINE)
            return
        self._enter_current_step()

    def skip(self) -> None:
        self.current_step_index = None
        self.hide_card()

    def _enter_current_step(self) -> None:
        step = TOUR_STEPS[self.current_step_index]
        shortcut_text = self.get_shortcut_text()
        self.show_step(self.current_step_index + 1, len(TOUR_STEPS), step.card_text.format(shortcut=shortcut_text))
        self.say_line(step.spoken_line.format(shortcut=shortcut_text))
