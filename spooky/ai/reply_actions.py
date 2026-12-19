"""
The hidden tags in Claude's reply that ask Spooky to do something, rather than say it:
<do> for a quick action, <drive> to use the computer, <agent> for a background job.
They are never spoken, and the app decides whether each one happens.
"""

import json
import re
from dataclasses import dataclass

from spooky.ai.spoken_commands import command_words

DO_TAG_PATTERN = re.compile(r"<do>(.*?)(?:</do>|$)", re.DOTALL)
DRIVE_TAG_PATTERN = re.compile(r"<drive>(.*?)(?:</drive>|$)", re.DOTALL)
AGENT_TAG_PATTERN = re.compile(r"<agent>(.*?)(?:</agent>|$)", re.DOTALL)
SUGGEST_TAG_PATTERN = re.compile(r"<suggest>(.*?)(?:</suggest>|\Z)", re.DOTALL | re.IGNORECASE)


def split_follow_ups(reply_text: str) -> tuple[str, tuple[str, ...]]:
    """Strip suggestions before interpreting any actions, memory, drawings or speech."""
    match = SUGGEST_TAG_PATTERN.search(reply_text)
    if match is None:
        return reply_text, ()
    cleaned_reply = SUGGEST_TAG_PATTERN.sub("", reply_text)
    if not match.group().lower().endswith("</suggest>") or len(match.group(1)) > 1024:
        return cleaned_reply, ()
    try:
        candidates = json.loads(match.group(1))
    except (ValueError, RecursionError):
        return cleaned_reply, ()
    if not isinstance(candidates, list):
        return cleaned_reply, ()
    questions = []
    for candidate in candidates:
        if not isinstance(candidate, str):
            continue
        question = " ".join(candidate.split())
        if not 4 <= len(question) <= 64 or not question.isprintable():
            continue
        if re.search(r"[<>\[\]]|https?://|sk-ant-|@|\d{7}", question, re.IGNORECASE):
            continue
        if read_yes_or_no(question) is not None or any(question.casefold() == prior.casefold() for prior in questions):
            continue
        questions.append(question)
        if len(questions) == 2:
            break
    return cleaned_reply, tuple(questions)

APPROVALS = {
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "allow", "allow it", "go ahead", "do it",
    "please do", "yes please", "yes go ahead", "yes do it", "please go ahead", "allow once",
    "हाँ", "हां", "हाँ कर दो", "हां कर दो", "haan", "haan kar do", "han kar do",
}
REFUSALS = {
    "no", "nope", "not now", "don't", "do not", "cancel", "never mind", "nevermind", "stop",
    "no thanks", "no thank you", "no please", "don't do it", "do not do it", "please stop",
    "नहीं", "नही", "मत करो", "अभी नहीं", "रुको", "रुक जाओ", "nahi", "nahin", "mat karo", "abhi nahi", "ruko",
}


@dataclass(frozen=True)
class AgentRequest:
    title: str
    task: str


@dataclass(frozen=True)
class ReplyActions:
    quick_action_records: tuple[str, ...] = ()
    drive_task: str | None = None
    agent_request: AgentRequest | None = None

    @property
    def is_empty(self) -> bool:
        return not self.quick_action_records and self.drive_task is None and self.agent_request is None


def remove_action_tags(reply_text: str) -> str:
    without_tags = reply_text
    for tag_pattern in (DO_TAG_PATTERN, DRIVE_TAG_PATTERN, AGENT_TAG_PATTERN):
        without_tags = tag_pattern.sub("", without_tags)
    return without_tags.strip()


def read_reply_actions(reply_text: str) -> ReplyActions:
    drive_tasks = [task.strip() for task in DRIVE_TAG_PATTERN.findall(reply_text) if task.strip()]
    agent_request = None
    for record_text in AGENT_TAG_PATTERN.findall(reply_text):
        try:
            record = json.loads(record_text)
            if str(record["task"]).strip():
                agent_request = AgentRequest(title=str(record.get("title") or "Spooky result").strip(), task=str(record["task"]).strip())
        except (ValueError, KeyError, TypeError):
            continue
    return ReplyActions(
        quick_action_records=tuple(record.strip() for record in DO_TAG_PATTERN.findall(reply_text) if record.strip()),
        drive_task=drive_tasks[-1] if drive_tasks else None,
        agent_request=agent_request,
    )


def read_yes_or_no(spoken_text: str) -> bool | None:
    """True, False, or None if this isn't an answer to a yes-or-no question."""
    # A prefix like "yes" in "yes, but don't do it" is never approval.
    cleaned_text = command_words(spoken_text)
    if cleaned_text in APPROVALS:
        return True
    if cleaned_text in REFUSALS:
        return False
    return None


def starts_like_approval(spoken_text: str) -> bool:
    words = command_words(spoken_text)
    return any(words.startswith(approval + " ") for approval in APPROVALS)
