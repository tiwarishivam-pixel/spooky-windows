"""
The hidden tags in Claude's reply that ask Spooky to do something, rather than say it:
<do> for a quick action, <drive> to use the computer, <agent> for a background job.
They are never spoken, and the app decides whether each one happens.
"""

import json
import re
from dataclasses import dataclass

DO_TAG_PATTERN = re.compile(r"<do>(.*?)(?:</do>|$)", re.DOTALL)
DRIVE_TAG_PATTERN = re.compile(r"<drive>(.*?)(?:</drive>|$)", re.DOTALL)
AGENT_TAG_PATTERN = re.compile(r"<agent>(.*?)(?:</agent>|$)", re.DOTALL)

_YES_PATTERN = re.compile(r"^(yes|yeah|yep|yup|sure|ok|okay|allow( it)?|go ahead|do it|please do)\b", re.IGNORECASE)
_NO_PATTERN = re.compile(r"^(no|nope|not now|don't|do not|cancel|never mind|nevermind|stop)\b", re.IGNORECASE)
MOST_WORDS_IN_A_YES_OR_NO = 5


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
    cleaned_text = spoken_text.strip().rstrip(".!?")
    if len(cleaned_text.split()) > MOST_WORDS_IN_A_YES_OR_NO:
        return None
    if _YES_PATTERN.match(cleaned_text):
        return True
    if _NO_PATTERN.match(cleaned_text):
        return False
    return None
