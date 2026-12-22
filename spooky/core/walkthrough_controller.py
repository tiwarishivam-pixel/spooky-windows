"""
Guide a task one step at a time and keep its progress available for resuming.

  start    Claude's answer to "how do I ..." gives the first step plus a
           <step> record, and the walkthrough begins with that ledger.
  a step   Spooky says it and points; a ring marks the control to click.
  waiting  The user's click is checked against that control with Windows UI
           Automation:
             on target  the step is done: wait for the screen to settle (a
                        page loading, a menu opening), then ask Claude for the
                        next step with the ledger and a fresh screenshot.
             elsewhere  a quick "this one" nudge, no AI call. If the screen
                        changes anyway (a shortcut, another way round), look again.
           For a step where they type, Enter (or a click) means they're done.
  talking  "stop" ends it; anything else goes to Claude with the ledger.
  done     Claude says the goal is reached.

The ledger is saved after every change, so "continue" resumes after a pause
or a restart. Main thread only; the UI Automation lookup and the wait for the
screen to settle run on short-lived background threads.
"""

import ctypes
import enum
import logging
import math
import os
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QPointF, QRect, QSize, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication

from spooky.ai.pointing_refiner import label_matches_control
from spooky.ai.walkthrough_ledger import StepReport, WalkthroughLedger, WalkthroughStep, is_stop_request
from spooky.core.main_thread_invoker import MainThreadInvoker
from spooky.screen.click_watcher import ClickWatcher
from spooky.screen.screen_capture import ScreenCapture
from spooky.screen.screen_change_watcher import wait_for_screen_to_settle
from spooky.screen.ui_automation_lookup import ControlUnderPoint, find_controls_at_physical_point

logger = logging.getLogger(__name__)

# Without a control's exact edges, a click this close (logical pixels) to where
# Spooky pointed counts as on target.
CLICK_TOLERANCE_LOGICAL_PIXELS = 30
# Clicks a few pixels outside a control's edge still mean it.
CONTROL_EDGE_TOLERANCE_PHYSICAL_PIXELS = 6
# The ring around a target without known edges.
UNKNOWN_CONTROL_RING_HALF_SIZE = 22
# "This one" nudges for clicks off target, at most this often.
SECONDS_BETWEEN_NUDGES = 4.0
NUDGE_BUBBLE_TEXT = "this one"
# A walkthrough nobody touches for this long goes to sleep; "continue" wakes it.
IDLE_PAUSE_MILLISECONDS = 8 * 60 * 1000
STOPPED_UTTERANCE = "okay, stopping here. say continue whenever you want to pick it back up."


class WalkthroughPhase(enum.Enum):
    INACTIVE = "inactive"
    # Claude is working out or saying a step.
    EXPLAINING_STEP = "explaining_step"
    WAITING_FOR_ACTION = "waiting_for_action"
    # The user acted; waiting for the screen to stop changing before looking again.
    SETTLING = "settling"


@dataclass(frozen=True)
class WalkthroughTarget:
    """The control a step asks the user to click, as Spooky's pointing found it."""

    label: str
    # Qt global logical pixels.
    position: QPointF
    # Exact edges from UI Automation (physical pixels), when it found the control.
    control: ControlUnderPoint | None
    screen_capture: ScreenCapture

    def marker_box(self) -> tuple[float, float, float, float]:
        """Where to draw the ring, in logical pixels."""
        if self.control is not None:
            top_left = self.screen_capture.physical_to_logical(self.control.left, self.control.top)
            bottom_right = self.screen_capture.physical_to_logical(self.control.right, self.control.bottom)
            return (top_left.x(), top_left.y(), bottom_right.x(), bottom_right.y())
        half_size = UNKNOWN_CONTROL_RING_HALF_SIZE
        return (
            self.position.x() - half_size,
            self.position.y() - half_size,
            self.position.x() + half_size,
            self.position.y() + half_size,
        )


def is_click_on_target(
    click_physical_x: float,
    click_physical_y: float,
    target: WalkthroughTarget,
    clicked_controls: list[ControlUnderPoint],
) -> bool:
    """
    The control's own edges decide when UI Automation knows them. Otherwise a
    clicked control named like the target counts, or a click right where
    Spooky pointed.
    """
    if target.control is not None:
        tolerance = CONTROL_EDGE_TOLERANCE_PHYSICAL_PIXELS
        return (
            target.control.left - tolerance <= click_physical_x <= target.control.right + tolerance
            and target.control.top - tolerance <= click_physical_y <= target.control.bottom + tolerance
        )
    if target.label and any(label_matches_control(target.label, clicked_control) for clicked_control in clicked_controls):
        return True
    click_position = target.screen_capture.physical_to_logical(click_physical_x, click_physical_y)
    distance = math.hypot(click_position.x() - target.position.x(), click_position.y() - target.position.y())
    return distance <= CLICK_TOLERANCE_LOGICAL_PIXELS


def is_point_on_own_window(physical_x: int, physical_y: int) -> bool:
    """True for clicks on Spooky's own windows (its panel), which never count as a step."""
    user32 = ctypes.windll.user32
    window_handle = user32.WindowFromPoint(wintypes.POINT(physical_x, physical_y))
    if not window_handle:
        return False
    process_identifier = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window_handle, ctypes.byref(process_identifier))
    return process_identifier.value == os.getpid()


class WalkthroughController(QObject):
    instruction_changed = Signal(str)
    active_changed = Signal(bool)

    def __init__(
        self,
        main_thread_invoker: MainThreadInvoker,
        ledger_file_path: Path,
        request_step: Callable[[str], None],
        show_target_marker: Callable[[tuple[float, float, float, float], QRect], None],
        clear_target_marker: Callable[[], None],
        nudge_towards: Callable[[QPointF, str], None],
        stop_speaking: Callable[[], None],
        say_short_line: Callable[[str], None],
    ) -> None:
        super().__init__()
        self.main_thread_invoker = main_thread_invoker
        self.ledger_file_path = ledger_file_path
        # Asks Claude for the next step: the manager sends the ledger, what just
        # happened and a fresh screenshot, and reports back via handle_step_reply.
        self.request_step = request_step
        self.show_target_marker = show_target_marker
        self.clear_target_marker = clear_target_marker
        self.nudge_towards = nudge_towards
        self.stop_speaking = stop_speaking
        self.say_short_line = say_short_line

        self.phase = WalkthroughPhase.INACTIVE
        self.ledger: WalkthroughLedger | None = None
        self.target: WalkthroughTarget | None = None
        # Controls clicked instead of the target since the last step, told to Claude next time.
        self.missed_control_names: list[str] = []
        # Whether the step on screen has already gone into the ledger as done (a target click, Enter).
        self.is_current_step_recorded = False
        # What was last reported to Claude, kept for the ledger when a step has to be repeated.
        self.last_event_description = ""
        self.last_nudge_time = 0.0
        self.passive_screen_checks = 0
        self.settle_stop_event: threading.Event | None = None
        self.click_watcher = ClickWatcher(
            on_left_click=lambda physical_x, physical_y: self.main_thread_invoker.run_later(
                lambda: self._handle_click(physical_x, physical_y)
            ),
            on_enter_key=lambda: self.main_thread_invoker.run_later(self._handle_enter_key),
            on_escape_key=lambda: self.main_thread_invoker.run_later(lambda: self.stop(announce=False)),
        )
        self.idle_timer = QTimer(self)
        self.idle_timer.setSingleShot(True)
        self.idle_timer.setInterval(IDLE_PAUSE_MILLISECONDS)
        self.idle_timer.timeout.connect(self._pause_when_idle)

    # MARK: State

    @property
    def is_active(self) -> bool:
        return self.phase != WalkthroughPhase.INACTIVE

    @property
    def is_waiting_for_action(self) -> bool:
        return self.phase == WalkthroughPhase.WAITING_FOR_ACTION

    def has_resumable_walkthrough(self) -> bool:
        saved_ledger = WalkthroughLedger.load(self.ledger_file_path)
        return saved_ledger is not None and not saved_ledger.is_finished

    # MARK: Starting and stopping

    def start(self, step_report: StepReport, user_request: str, task_id: str | None = None) -> None:
        """A normal answer just began a walkthrough: its first step is being spoken now."""
        self._cancel_settling()
        self.ledger = WalkthroughLedger(goal=step_report.goal or user_request[:160], task_id=task_id)
        self.ledger.apply_step_report(step_report)
        self.ledger.save(self.ledger_file_path)
        self.target = None
        self.missed_control_names = []
        self.is_current_step_recorded = False
        self.last_event_description = ""
        self.passive_screen_checks = 0
        if step_report.pause:
            self._end()
            return
        self.phase = WalkthroughPhase.WAITING_FOR_ACTION
        self.click_watcher.start()
        self.instruction_changed.emit(self.ledger.current_step.instruction if self.ledger.current_step else "")
        self.active_changed.emit(True)
        self.idle_timer.start()
        logger.info("Walkthrough started (%d planned steps)", len(self.ledger.plan))

    def resume_saved(self) -> bool:
        """'continue': picks the saved walkthrough back up. False if there is none to resume."""
        saved_ledger = WalkthroughLedger.load(self.ledger_file_path)
        if saved_ledger is None or saved_ledger.is_finished:
            return False
        self._cancel_settling()
        self.ledger = saved_ledger
        self.passive_screen_checks = 0
        self.ledger.save(self.ledger_file_path)
        self.target = None
        self.missed_control_names = []
        self.is_current_step_recorded = False
        self.click_watcher.start()
        self.active_changed.emit(True)
        logger.info("Walkthrough resumed at step %d", self.ledger.completed_step_count + 1)
        self._ask_for_step("the user came back and said continue. look at the screen and carry on from where they are.")
        return True

    def stop(self, announce: bool) -> None:
        if not self.is_active:
            return
        logger.info("Walkthrough stopped at step %d", self.ledger.completed_step_count + 1 if self.ledger else 0)
        self.stop_speaking()
        self._end()
        if announce:
            self.say_short_line(STOPPED_UTTERANCE)

    def _end(self) -> None:
        self._cancel_settling()
        self.phase = WalkthroughPhase.INACTIVE
        self.target = None
        self.click_watcher.stop()
        self.idle_timer.stop()
        self.clear_target_marker()
        self.instruction_changed.emit("")
        self.active_changed.emit(False)
        if self.ledger is not None:
            self.ledger.save(self.ledger_file_path)

    def _pause_when_idle(self) -> None:
        if self.is_waiting_for_action:
            logger.info("Walkthrough paused after %d minutes without a click", IDLE_PAUSE_MILLISECONDS // 60000)
            self._end()

    # MARK: Replies from Claude

    def handle_step_reply(self, step_report: StepReport | None) -> None:
        """A walkthrough reply has been written (it may still be being spoken)."""
        if not self.is_active or self.ledger is None:
            return
        previous_step = self.ledger.current_step
        if step_report is None:
            # Claude left the record out: keep waiting on the step the user is on.
            logger.info("Walkthrough reply had no step record; keeping the current step")
        else:
            if step_report.pause:
                self._end()
                return
            # The initial goal stays fixed even if a wrong turn changes the screen.
            self.ledger.apply_step_report(step_report)
            new_step = self.ledger.current_step
            if (self.is_current_step_recorded and previous_step is not None and new_step is not None
                    and previous_step.instruction == new_step.instruction and self.ledger.completed_steps):
                # A click was observed, but the expected result didn't appear.
                self.ledger.completed_steps.pop()
                self.is_current_step_recorded = False
            if previous_step is not None and not self.is_current_step_recorded:
                if self.missed_control_names and not self.ledger.is_finished:
                    self.ledger.record_failed_attempt(f"{previous_step.instruction}: clicked elsewhere")
                elif self.ledger.is_finished or (new_step is not None and new_step.instruction != previous_step.instruction):
                    # Claude moved on, so the step was done some other way (typed, a shortcut).
                    self.ledger.record_completed_step(previous_step.instruction)
                elif self.last_event_description:
                    # The same step again: note what happened so it isn't repeated the same way.
                    self.ledger.record_failed_attempt(f"{previous_step.instruction}: {self.last_event_description}")
            if new_step is not previous_step:
                self.is_current_step_recorded = False
            self.ledger.save(self.ledger_file_path)
        if self.ledger.is_finished:
            logger.info("Walkthrough finished after %d steps", self.ledger.completed_step_count)
            self._end()
            return
        self.missed_control_names = []
        self.phase = WalkthroughPhase.WAITING_FOR_ACTION
        self.idle_timer.start()
        current_step = self.ledger.current_step
        self.instruction_changed.emit(current_step.instruction if current_step else "")
        logger.info(
            "Walkthrough step %d ready (%s%s)",
            self.ledger.completed_step_count + 1,
            current_step.kind if current_step else "?",
            " with target" if current_step and current_step.target_label else "",
        )

    def set_target(self, target: WalkthroughTarget | None) -> None:
        """Where Spooky's pointing landed for the current step: ring it and check clicks against it."""
        if not self.is_waiting_for_action:
            return
        self.target = target
        if target is None:
            self.clear_target_marker()
            return
        self.show_target_marker(target.marker_box(), target.screen_capture.screen_geometry)

    def move_target(self, moved_x: float, moved_y: float) -> None:
        """The canvas already moved. Shift hit testing and nudges by the same amount."""
        if (self.is_waiting_for_action and self.ledger and self.ledger.current_step
                and self.ledger.current_step.kind == "scroll" and max(abs(moved_x), abs(moved_y)) >= 4):
            # A scroll needn't trigger a page change. Settle once per wheel gesture.
            self.handle_screen_changed()
            return
        if self.target is None or not self.is_waiting_for_action:
            return
        control = self.target.control
        if control is not None:
            ratio = self.target.screen_capture.device_pixel_ratio
            physical_x, physical_y = round(moved_x * ratio), round(moved_y * ratio)
            control = replace(
                control, left=control.left + physical_x, right=control.right + physical_x,
                top=control.top + physical_y, bottom=control.bottom + physical_y,
            )
        position = self.target.position + QPointF(moved_x, moved_y)
        if not self.target.screen_capture.screen_geometry.contains(position.toPoint()):
            # An off-screen tip can land on another app or monitor. Rescan once
            # the view settles, subject to the same passive refresh limit.
            self.handle_screen_changed()
            return
        self.target = replace(self.target, position=position, control=control)

    # MARK: What the user does

    def handle_user_words(self, transcript: str) -> None:
        """The user said something during the walkthrough (push-to-talk or "hey spooky")."""
        if is_stop_request(transcript):
            self.stop(announce=True)
            return
        self.passive_screen_checks = 0
        self._ask_for_step(f'the user said: "{transcript}"')

    def handle_screen_changed(self) -> None:
        """The screen changed in a way no checked click explains: a shortcut, a dialog, another way round."""
        if self.is_waiting_for_action:
            # Video or auto-refresh can resemble repeated navigation. Only the
            # user's next action should allow more automatic screen requests.
            if self.passive_screen_checks >= 2:
                self.stop(announce=True)
                return
            self.passive_screen_checks += 1
            self._settle_then_ask("the screen changed (they may have used a shortcut or another way). check what they did.")

    def _handle_click(self, physical_x: int, physical_y: int) -> None:
        if not self.is_waiting_for_action:
            return
        current_step = self.ledger.current_step if self.ledger else None
        target = self.target

        def look_up_clicked_control() -> None:
            # Background thread: UI Automation can take tens of milliseconds.
            if is_point_on_own_window(physical_x, physical_y):
                return
            clicked_controls = find_controls_at_physical_point(physical_x, physical_y)
            self.main_thread_invoker.run_later(
                lambda: self._judge_click(physical_x, physical_y, clicked_controls, current_step, target)
            )

        threading.Thread(target=look_up_clicked_control, name="walkthrough-click", daemon=True).start()

    def _judge_click(
        self,
        physical_x: int,
        physical_y: int,
        clicked_controls: list[ControlUnderPoint],
        step_at_click: WalkthroughStep | None,
        target_at_click: WalkthroughTarget | None,
    ) -> None:
        if not self.is_waiting_for_action:
            return
        if self.ledger is None or step_at_click is not self.ledger.current_step:
            return  # a newer step arrived while the click was being looked at
        self.passive_screen_checks = 0
        clicked_name = clicked_controls[0].name if clicked_controls and clicked_controls[0].name else "something"

        if step_at_click is None or step_at_click.kind != "click" or target_at_click is None:
            # Typing and looking steps, or a target Spooky couldn't place: the click
            # is the user moving on, and the new screen will show what they did.
            self._settle_then_ask(f"the user clicked {clicked_name!r}.")
            return

        if is_click_on_target(physical_x, physical_y, target_at_click, clicked_controls):
            logger.info("Walkthrough: clicked the target")
            self.ledger.record_completed_step(step_at_click.instruction)
            self.is_current_step_recorded = True
            self.ledger.save(self.ledger_file_path)
            self.clear_target_marker()
            self._settle_then_ask(f"the user clicked {target_at_click.label!r}, as asked.")
            return

        logger.info("Walkthrough: clicked a different control")
        self.missed_control_names.append(clicked_name)
        del self.missed_control_names[:-5]
        if time.monotonic() - self.last_nudge_time >= SECONDS_BETWEEN_NUDGES:
            self.last_nudge_time = time.monotonic()
            self.nudge_towards(target_at_click.position, NUDGE_BUBBLE_TEXT)

    def _handle_enter_key(self) -> None:
        current_step = self.ledger.current_step if self.ledger else None
        if self.is_waiting_for_action and current_step is not None and current_step.kind in ("type", "enter"):
            self.passive_screen_checks = 0
            self.ledger.record_completed_step(current_step.instruction)
            self.is_current_step_recorded = True
            self.ledger.save(self.ledger_file_path)
            event = "the user typed and pressed enter." if current_step.kind == "type" else "the user pressed enter."
            self._settle_then_ask(event)

    # MARK: Asking for the next step

    def _settle_then_ask(self, event_description: str) -> None:
        """Waits for the screen to stop changing (on a background thread), then asks Claude."""
        self._cancel_settling()
        self.phase = WalkthroughPhase.SETTLING
        self.instruction_changed.emit("")
        self.idle_timer.stop()
        self.clear_target_marker()
        # Whatever Spooky was still saying about the old step no longer matters.
        self.stop_speaking()
        settle_stop_event = threading.Event()
        self.settle_stop_event = settle_stop_event
        if self.missed_control_names:
            event_description += f" before that they clicked {', '.join(repr(name) for name in self.missed_control_names)} by mistake."
        screen_area = self._physical_area_to_watch()

        def wait_then_ask() -> None:
            settled = wait_for_screen_to_settle(screen_area, settle_stop_event) if screen_area is not None else True
            if settle_stop_event.is_set():
                return
            self.main_thread_invoker.run_later(lambda: self._ask_after_settling(settle_stop_event, event_description, settled))

        threading.Thread(target=wait_then_ask, name="walkthrough-settle", daemon=True).start()

    def _ask_after_settling(self, settle_stop_event: threading.Event, event_description: str, settled: bool) -> None:
        if settle_stop_event.is_set() or self.phase != WalkthroughPhase.SETTLING:
            return
        if not settled:
            event_description += " the screen was still changing (maybe still loading) when this screenshot was taken."
        self._ask_for_step(event_description)

    def _ask_for_step(self, event_description: str) -> None:
        self._cancel_settling()
        self.last_event_description = event_description
        self.phase = WalkthroughPhase.EXPLAINING_STEP
        self.instruction_changed.emit("")
        self.target = None
        self.clear_target_marker()
        self.idle_timer.stop()
        self.request_step(event_description)

    def _cancel_settling(self) -> None:
        if self.settle_stop_event is not None:
            self.settle_stop_event.set()
            self.settle_stop_event = None

    def _physical_area_to_watch(self) -> QRect | None:
        """The screen the step is on (else the mouse's), in physical pixels; Qt keeps its top-left the same in both."""
        if self.target is not None:
            screen_capture = self.target.screen_capture
            return QRect(screen_capture.screen_geometry.topLeft(), screen_capture.full_resolution_image.size())
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return None
        geometry = screen.geometry()
        pixel_ratio = screen.devicePixelRatio()
        return QRect(geometry.topLeft(), QSize(round(geometry.width() * pixel_ratio), round(geometry.height() * pixel_ratio)))
