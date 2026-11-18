"""
The task ledger behind step-by-step walkthroughs.

A walkthrough guides the user through a whole task one click at a time:
Spooky points at the next control, waits for the click, then works out the
next step from a fresh screenshot. HeyClicky caps this at 15 steps because
every step drags the whole conversation along. Spooky doesn't: each step sends
Claude only this ledger (the goal, the plan, what's done, what failed and the
step the user is on) plus the new screenshot, so step 50 costs about what
step 5 does and the goal is never lost. It is saved to disk after every
change, so "continue" picks it back up after a pause or a restart.

Claude keeps the ledger current through a <step>{...}</step> record at the
very end of each walkthrough reply. The record is never spoken.

Plain Python, unit-tested.
"""

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# Also matches an unclosed tag at the very end, so a cut-off reply never gets it read out.
STEP_TAG_PATTERN = re.compile(r"<step>(.*?)(?:</step>|\Z)", re.DOTALL)
EXPLICIT_WALKTHROUGH_PATTERN = re.compile(
    r"\b(walk me through|guide me through|step[ -]by[ -]step|one step at a time|take me through)\b",
    re.IGNORECASE,
)
STEP_KINDS = ("click", "type", "look")
# Older finished steps are only counted, so a long task keeps a short ledger.
MAXIMUM_DETAILED_COMPLETED_STEPS = 25
MAXIMUM_FAILED_ATTEMPTS_KEPT = 8
MAXIMUM_PLAN_STAGES = 12
MAXIMUM_FIELD_LENGTH = 160


def is_explicit_walkthrough_request(text: str) -> bool:
    """Only requests that explicitly ask for guided steps use a task credit."""
    return EXPLICIT_WALKTHROUGH_PATTERN.search(text) is not None


@dataclass
class WalkthroughStep:
    # What the user should do, in a few words ("open the File menu").
    instruction: str
    # The [POINT] label of the control to click; empty for type and look steps.
    target_label: str = ""
    # "click" (click the target), "type" (type, then press Enter or click on),
    # or "look" (nothing to do; Spooky is showing something).
    kind: str = "click"
    # What should appear once the step is done ("a menu opens").
    expect: str = ""


@dataclass(frozen=True)
class StepReport:
    """What one walkthrough reply's <step> record says."""

    goal: str
    plan: tuple[str, ...]
    step: WalkthroughStep | None
    is_done: bool


@dataclass
class WalkthroughLedger:
    goal: str
    task_id: str | None = None
    plan: list[str] = field(default_factory=list)
    completed_steps: list[str] = field(default_factory=list)
    earlier_completed_step_count: int = 0
    failed_attempts: list[str] = field(default_factory=list)
    current_step: WalkthroughStep | None = None
    is_finished: bool = False

    @property
    def completed_step_count(self) -> int:
        return self.earlier_completed_step_count + len(self.completed_steps)

    def record_completed_step(self, summary: str) -> None:
        self.completed_steps.append(summary[:MAXIMUM_FIELD_LENGTH])
        if len(self.completed_steps) > MAXIMUM_DETAILED_COMPLETED_STEPS:
            self.completed_steps.pop(0)
            self.earlier_completed_step_count += 1

    def record_failed_attempt(self, note: str) -> None:
        self.failed_attempts.append(note[:MAXIMUM_FIELD_LENGTH])
        del self.failed_attempts[:-MAXIMUM_FAILED_ATTEMPTS_KEPT]

    def apply_step_report(self, step_report: StepReport) -> None:
        if step_report.plan:
            self.plan = list(step_report.plan)
        if step_report.is_done:
            self.is_finished = True
            self.current_step = None
        elif step_report.step is not None:
            self.current_step = step_report.step

    def to_prompt_text(self) -> str:
        """The ledger as Claude reads it with each step's screenshot."""
        lines = [f"goal: {self.goal}"]
        if self.plan:
            lines.append("plan:")
            lines.extend(f"  {stage_number}. {stage}" for stage_number, stage in enumerate(self.plan, start=1))
        lines.append(f"steps done so far: {self.completed_step_count}")
        if self.earlier_completed_step_count:
            lines.append(f"  ({self.earlier_completed_step_count} earlier steps, all done)")
        lines.extend(f"  - {completed_step}" for completed_step in self.completed_steps)
        if self.failed_attempts:
            lines.append("tried and didn't work (don't repeat these the same way):")
            lines.extend(f"  - {failed_attempt}" for failed_attempt in self.failed_attempts)
        if self.current_step is not None:
            lines.append(f"the step the user was on (step {self.completed_step_count + 1}):")
            lines.append(f"  instruction: {self.current_step.instruction}")
            if self.current_step.target_label:
                lines.append(f"  target: {self.current_step.target_label}")
            lines.append(f"  kind: {self.current_step.kind}")
            if self.current_step.expect:
                lines.append(f"  expected after it: {self.current_step.expect}")
        return "\n".join(lines)

    # MARK: Saving

    def save(self, file_path: Path) -> None:
        try:
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        except OSError as error:
            logger.warning("Could not save the walkthrough ledger (%s)", type(error).__name__)

    @staticmethod
    def load(file_path: Path) -> "WalkthroughLedger | None":
        try:
            saved_values = json.loads(file_path.read_text(encoding="utf-8"))
            current_step_values = saved_values.pop("current_step", None)
            ledger = WalkthroughLedger(**saved_values)
            ledger.current_step = WalkthroughStep(**current_step_values) if current_step_values else None
            return ledger
        except FileNotFoundError:
            return None
        except (OSError, ValueError, TypeError) as error:
            logger.warning("Could not read the saved walkthrough (%s)", type(error).__name__)
            return None


def extract_step_report(reply_text: str) -> tuple[str, StepReport | None]:
    """
    Removes every <step> record from the reply. Returns the reply without them
    and the last record that could be read (None if there was none).
    """
    step_report: StepReport | None = None
    for tag_match in STEP_TAG_PATTERN.finditer(reply_text):
        step_report = _read_step_report(tag_match.group(1)) or step_report
    text_without_records = STEP_TAG_PATTERN.sub("", reply_text)
    return re.sub(r"[ \t]{2,}", " ", text_without_records).strip(), step_report


def _read_step_report(record_text: str) -> StepReport | None:
    try:
        record = json.loads(record_text.strip())
    except json.JSONDecodeError:
        logger.info("Skipping a walkthrough step record with malformed JSON")
        return None
    if not isinstance(record, dict):
        return None
    is_done = record.get("done") is True
    instruction = _short_text(record.get("instruction"))
    kind = str(record.get("kind", "click")).lower()
    if kind not in STEP_KINDS:
        kind = "click"
    step = None
    if instruction and not is_done:
        step = WalkthroughStep(
            instruction=instruction,
            target_label=_short_text(record.get("target")),
            kind=kind,
            expect=_short_text(record.get("expect")),
        )
    raw_plan = record.get("plan")
    plan = tuple(_short_text(stage) for stage in raw_plan[:MAXIMUM_PLAN_STAGES] if _short_text(stage)) if isinstance(raw_plan, list) else ()
    if step is None and not is_done:
        return None
    return StepReport(goal=_short_text(record.get("goal")), plan=plan, step=step, is_done=is_done)


def _short_text(raw_value) -> str:
    return str(raw_value).strip()[:MAXIMUM_FIELD_LENGTH] if isinstance(raw_value, (str, int, float)) else ""


# Said on its own during a walkthrough, these end it; "continue" resumes a saved one.
STOP_WALKTHROUGH_PHRASES = (
    "stop", "cancel", "quit", "exit", "never mind", "nevermind", "stop the walkthrough", "end the walkthrough",
    "that's enough", "stop guiding me",
)
RESUME_WALKTHROUGH_PHRASES = ("continue", "keep going", "resume", "carry on", "go on", "let's continue", "continue the walkthrough")


def _normalized_words(transcript: str) -> str:
    return " ".join(re.findall(r"[a-z']+", transcript.lower().replace("hey spooky", "")))


def is_stop_request(transcript: str) -> bool:
    return _normalized_words(transcript) in STOP_WALKTHROUGH_PHRASES


def is_resume_request(transcript: str) -> bool:
    return _normalized_words(transcript) in RESUME_WALKTHROUGH_PHRASES
