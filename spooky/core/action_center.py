"""
Decides whether what Claude asked for in its reply happens, and runs it: quick actions,
using the computer, background jobs. Claude can only ask, because its reply is shaped
by whatever is on the screen; the person answers on a card that Claude can't see.

Main thread, except the jobs it starts.
"""

import logging
import os
import threading
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QTimer

from spooky.actions.computer_driver import DesktopDriver
from spooky.actions.quick_actions import QuickAction, parse_quick_action, run_quick_action
from spooky.ai.reply_actions import AgentRequest, ReplyActions, read_yes_or_no
from spooky.core.background_agents import BackgroundAgentJob, run_background_agent
from spooky.core.computer_use_session import TakeoverWatcher, run_computer_use_task
from spooky.core.spooky_account import SpookyAccountError
from spooky.core.task_recovery import TaskCheckpoint, TaskRecoveryStore
from spooky.ui.action_card import ActionCard, ActionCardStack

logger = logging.getLogger(__name__)

PERMISSION_TIMEOUT_MILLISECONDS = 30_000
# So the hand that just clicked Allow doesn't count as taking back control.
SECONDS_BEFORE_DRIVING_STARTS = 2.0
MAXIMUM_RUNNING_AGENTS = 3
DRIVE_RISK_TEXT = (
    "It will move your mouse and type on this screen, using your real accounts and files. Stay and watch: "
    "move the mouse or press Esc to take back control at any time. It stops before sending, buying, deleting or "
    "signing in, but it can make mistakes, and things on screen can try to mislead it."
)
HANDS_OFF_LINE = "okay, hands off the mouse. move it whenever you want control back."


class ActionCenter(QObject):
    def __init__(
        self,
        create_task_client: Callable,
        main_thread_invoker,
        user_preferences,
        card_stack: ActionCardStack,
        capture_screen: Callable,
        say_line: Callable[[str], None],
        results_folder: Path,
        refresh_account: Callable[[], None] | None = None,
        task_recovery_store: TaskRecoveryStore | None = None,
    ) -> None:
        super().__init__()
        # One per task: the worker charges the first request of a task and not the rest.
        self.create_task_client = create_task_client
        self.main_thread_invoker = main_thread_invoker
        self.user_preferences = user_preferences
        self.card_stack = card_stack
        self.capture_screen = capture_screen
        self.say_line = say_line
        self.refresh_account = refresh_account
        self.results_folder = results_folder
        self.task_recovery_store = task_recovery_store
        self.permission_card: ActionCard | None = None
        self.answer_permission: Callable[[bool], None] | None = None
        self.permission_timer = QTimer(self)
        self.permission_timer.setSingleShot(True)
        self.permission_timer.timeout.connect(lambda: self._answer_pending_permission(False))
        self.drive_stop_event: threading.Event | None = None
        self.drive_card: ActionCard | None = None
        self.running_jobs: list[BackgroundAgentJob] = []
        if self.task_recovery_store is not None:
            QTimer.singleShot(0, self._offer_saved_recoveries)

    # MARK: What the reply asked for

    def handle_reply_actions(self, reply_actions: ReplyActions) -> None:
        if reply_actions.is_empty:
            return
        for record_text in reply_actions.quick_action_records:
            quick_action = parse_quick_action(record_text)
            if quick_action is not None:
                self._request_quick_action(quick_action)
        if reply_actions.drive_task is not None:
            self._request_driving(reply_actions.drive_task)
        if reply_actions.agent_request is not None:
            self._start_agent(reply_actions.agent_request)

    def handle_user_words(self, spoken_text: str) -> bool:
        """True if these words answered the waiting card, so they aren't a question (and cost nothing)."""
        if self.answer_permission is None:
            return False
        answer = read_yes_or_no(spoken_text)
        if answer is None:
            return False
        self._answer_pending_permission(answer)
        return True

    # MARK: Permission

    def _ask_permission(self, title: str, body: str, on_allowed: Callable[[], None], always_allow_kind: str | None = None) -> None:
        # One question at a time: an unanswered one becomes a no, rather than being answered by accident.
        self._answer_pending_permission(False)
        card = ActionCard(self.card_stack)

        def answer(is_allowed: bool) -> None:
            self.answer_permission = None
            self.permission_card = None
            self.permission_timer.stop()
            card.dismiss()
            if is_allowed:
                on_allowed()

        def allow_always() -> None:
            self.user_preferences.always_allowed_actions = [*self.user_preferences.always_allowed_actions, always_allow_kind]
            answer(True)

        buttons = [("Allow once", lambda: answer(True))]
        if always_allow_kind is not None:
            buttons.append(("Always allow", allow_always))
        buttons.append(("Not now", lambda: answer(False)))
        card.set_contents(title, body, buttons)
        self.permission_card = card
        self.answer_permission = answer
        self.permission_timer.start(PERMISSION_TIMEOUT_MILLISECONDS)

    def _answer_pending_permission(self, is_allowed: bool) -> None:
        if self.answer_permission is not None:
            self.answer_permission(is_allowed)

    # MARK: Quick actions

    def _request_quick_action(self, quick_action: QuickAction) -> None:
        def run() -> None:
            # Opening things can be slow, and must not hold up the interface.
            threading.Thread(target=self._run_quick_action_safely, args=(quick_action,), name="quick-action", daemon=True).start()

        if not quick_action.needs_permission or quick_action.kind in self.user_preferences.always_allowed_actions:
            run()
            return
        self._ask_permission(quick_action.describe(), "Spooky is asking to do this. Say yes or no, or click.", run, always_allow_kind=quick_action.kind)

    def _run_quick_action_safely(self, quick_action: QuickAction) -> None:
        try:
            was_done = run_quick_action(quick_action)
        except OSError as error:
            logger.warning("Quick action failed (%s)", type(error).__name__)
            was_done = False
        if not was_done:
            self.say_line(f"i couldn't find {quick_action.target}." if quick_action.kind == "open_app" else "that didn't work, sorry.")

    # MARK: Using the computer

    @property
    def is_driving(self) -> bool:
        return self.drive_stop_event is not None

    def stop_driving(self) -> None:
        if self.drive_stop_event is not None:
            self.drive_stop_event.set()

    def _request_driving(self, task: str, recovery_checkpoint: TaskCheckpoint | None = None) -> None:
        if self.is_driving:
            return
        # No "always allow": every task gets its own yes, as Anthropic's guidance asks of products like this.
        def start_after_approval() -> None:
            if recovery_checkpoint is None:
                self._start_driving(task)
            else:
                self._start_driving(task, recovery_checkpoint)

        self._ask_permission(f"Let Spooky use your computer to: {task}", DRIVE_RISK_TEXT, start_after_approval)

    def _start_driving(self, task: str, recovery_checkpoint: TaskCheckpoint | None = None) -> None:
        stop_event = threading.Event()
        self.drive_stop_event = stop_event
        self.say_line(HANDS_OFF_LINE)
        self.drive_card = ActionCard(self.card_stack)
        self.drive_card.set_contents("Spooky is using your computer", "Move the mouse or press Esc to stop.", [])
        threading.Thread(target=self._run_driving, args=(task, stop_event, recovery_checkpoint), name="computer-use", daemon=True).start()

    def _run_driving(self, task: str, stop_event: threading.Event, recovery_checkpoint: TaskCheckpoint | None = None) -> None:
        takeover_watcher = None
        result = None
        try:
            if stop_event.wait(SECONDS_BEFORE_DRIVING_STARTS):
                return

            def handle_takeover(reason: str) -> None:
                safe_reason = reason if reason in {"mouse moved", "escape pressed", "user spoke"} else "takeover"
                logger.info("Computer use: stopping (%s)", safe_reason)
                stop_event.set()

            takeover_watcher = TakeoverWatcher(handle_takeover)
            takeover_watcher.start()
            driver = DesktopDriver(
                capture_screen=lambda: self.main_thread_invoker.run_and_wait(self.capture_screen),
                on_cursor_moved=takeover_watcher.note_cursor_moved_by_spooky,
            )
            result = run_computer_use_task(
                self.create_task_client("computer_use"), task, driver.run_action, stop_event.is_set,
                recovery_store=self.task_recovery_store, resume_checkpoint=recovery_checkpoint,
                on_step_completed=lambda step, total: self.main_thread_invoker.run_later(
                    lambda: self._update_driving_progress(step, total)
                ),
            )
            if result.was_stopped_by_user and result.checkpoint_id and self.task_recovery_store is not None:
                self.task_recovery_store.delete(result.checkpoint_id)
            self.say_line(result.spoken_summary)
        except SpookyAccountError as error:
            # Out of questions, for example: the worker's own words say what to do.
            logger.info("Computer use refused (%s)", type(error).__name__)
            self.say_line(str(error))
        except Exception as error:
            logger.error("Computer use failed (%s)", type(error).__name__)
            self.say_line("something went wrong, so i've stopped.")
        finally:
            if takeover_watcher is not None:
                takeover_watcher.stop()
            self.main_thread_invoker.run_later(lambda: self._finish_driving(result))

    def _finish_driving(self, result=None) -> None:
        self.drive_stop_event = None
        if self.drive_card is not None:
            self.drive_card.dismiss()
            self.drive_card = None
        if self.refresh_account is not None:
            self.refresh_account()
        if result is not None and result.was_paused and result.checkpoint_id and self.task_recovery_store is not None:
            checkpoint = self.task_recovery_store.load(result.checkpoint_id)
            if checkpoint is not None:
                self._offer_recovery(checkpoint)

    def _update_driving_progress(self, step: int, total: int) -> None:
        if self.drive_card is not None:
            self.drive_card.set_contents("Spooky is using your computer", f"Step {step} of {total} complete. Move the mouse or press Esc to stop.", [])

    # MARK: Background jobs

    def _start_agent(self, agent_request: AgentRequest, recovery_checkpoint: TaskCheckpoint | None = None) -> None:
        if len(self.running_jobs) >= MAXIMUM_RUNNING_AGENTS:
            self.say_line("i've got a few things running already, so let's wait for one of those to finish.")
            return
        job = BackgroundAgentJob(
            title=agent_request.title, task=agent_request.task,
            recovery_checkpoint_id=recovery_checkpoint.checkpoint_id if recovery_checkpoint else None,
            recovery_messages=recovery_checkpoint.messages if recovery_checkpoint else None,
            recovery_steps_used=recovery_checkpoint.steps_used if recovery_checkpoint else 0,
        )
        self.running_jobs.append(job)
        card = ActionCard(self.card_stack)

        def stop() -> None:
            job.stop_event.set()
            card.set_contents(job.title, "Stopping…", [])

        card.set_contents(job.title, "Working on this in the background. You can carry on.", [("Stop", stop)])

        def report_progress(step: int, total: int) -> None:
            self.main_thread_invoker.run_later(
                lambda: card.set_contents(
                    job.title, f"Working in the background · step {step} of {total}.", [("Stop", stop)]
                )
            )

        logger.info("Background agent started")
        threading.Thread(
            target=run_background_agent,
            args=(
                self.create_task_client("background_agent"),
                job,
                self.results_folder,
                lambda finished_job: self.main_thread_invoker.run_later(lambda: self._finish_agent(finished_job, card)),
                self.task_recovery_store,
                recovery_checkpoint,
                report_progress,
            ),
            name="background-agent",
            daemon=True,
        ).start()

    def _finish_agent(self, job: BackgroundAgentJob, card: ActionCard) -> None:
        self.running_jobs.remove(job)
        if self.refresh_account is not None:
            self.refresh_account()
        if job.was_stopped:
            card.dismiss()
        elif job.result_file_path is not None:
            result_file_path = job.result_file_path

            def open_result() -> None:
                os.startfile(result_file_path)
                card.dismiss()

            card.set_contents(job.title, f"Ready: {result_file_path.name}", [("Open", open_result), ("Dismiss", card.dismiss)])
            self.say_line(f"that's ready: {job.title}.")
        elif job.was_paused and job.recovery_checkpoint_id and self.task_recovery_store is not None:
            checkpoint = self.task_recovery_store.load(job.recovery_checkpoint_id)
            if checkpoint is not None:
                card.set_contents(job.title, "This task reached its step limit. Resume later; it uses a new task credit.", [
                    ("Resume", lambda: self._resume_checkpoint(checkpoint, card)),
                    ("Discard", lambda: self._discard_checkpoint(checkpoint, card)),
                ])
                return
            card.dismiss()
        else:
            logger.warning("Background agent didn't finish")
            checkpoint = self.task_recovery_store.load(job.recovery_checkpoint_id) if self.task_recovery_store and job.recovery_checkpoint_id else None
            if checkpoint is not None:
                card.set_contents(job.title, "Saved progress is available. Resuming uses a new task credit.", [
                    ("Resume", lambda: self._resume_checkpoint(checkpoint, card)),
                    ("Discard", lambda: self._discard_checkpoint(checkpoint, card)),
                ])
            else:
                def retry() -> None:
                    card.dismiss()
                    self._start_agent(AgentRequest(job.title, job.task))

                card.set_contents(job.title, "That didn't finish.", [("Try again", retry), ("Dismiss", card.dismiss)])
            self.say_line(f"i couldn't finish that one: {job.title}.")

    def _offer_recovery(self, checkpoint: TaskCheckpoint) -> None:
        card = ActionCard(self.card_stack)
        card.set_contents(checkpoint.title, "Saved task progress found on this PC. Resuming uses a new task credit.", [
            ("Resume", lambda: self._resume_checkpoint(checkpoint, card)),
            ("Discard", lambda: self._discard_checkpoint(checkpoint, card)),
        ])

    def _offer_saved_recoveries(self) -> None:
        if self.task_recovery_store is None:
            return
        for checkpoint in self.task_recovery_store.list():
            self._offer_recovery(checkpoint)

    def _resume_checkpoint(self, checkpoint: TaskCheckpoint, card: ActionCard) -> None:
        card.dismiss()
        if checkpoint.task_kind == "computer_use":
            self._request_driving(checkpoint.task, checkpoint)
        else:
            self._start_agent(AgentRequest(checkpoint.title, checkpoint.task), checkpoint)

    def _discard_checkpoint(self, checkpoint: TaskCheckpoint, card: ActionCard) -> None:
        if self.task_recovery_store is not None:
            self.task_recovery_store.delete(checkpoint.checkpoint_id)
        card.dismiss()

    def stop_everything(self) -> None:
        self._answer_pending_permission(False)
        self.stop_driving()
        for job in self.running_jobs:
            job.stop_event.set()
