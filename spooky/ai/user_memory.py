"""
What Spooky remembers about the user between days (HeyClicky keeps a profile file
and remembers conversations from day to day). Everything stays on the PC, as plain
files the user can read, edit or delete.

Claude asks to remember something with a hidden <remember> tag at the end of its
answer, so memory costs no extra request and adds no wait. Facts are one per line
in memory.md, read fresh for every question, so the user's own edits count at once.
"""

import json
import logging
import re
import time
from pathlib import Path

logger = logging.getLogger(__name__)

MAXIMUM_REMEMBERED_FACTS = 40
MAXIMUM_FACT_CHARACTERS = 200
# Yesterday's chat still gives context in the morning; last week's would only confuse.
RECENT_CONVERSATION_MAX_AGE_SECONDS = 24 * 60 * 60
MEMORY_FILE_HEADING = "# What Spooky remembers about you. Edit or delete any line; Spooky reads this before every question.\n"

# Unclosed too: a reply cut off inside a tag must not be read aloud.
REMEMBER_TAG_PATTERN = re.compile(r"<remember>(.*?)(?:</remember>|$)", re.DOTALL)
FORGET_TAG_PATTERN = re.compile(r"<forget>(.*?)(?:</forget>|$)", re.DOTALL)
# "Write it for me": what Claude wants put into the user's app, never spoken.
WRITE_TAG_PATTERN = re.compile(r"<write>(.*?)(?:</write>|$)", re.DOTALL)
# A prompt rule asks for none of these; this is what enforces it.
SENSITIVE_WORDS_PATTERN = re.compile(r"\b(password|passcode|passphrase|otp|pin|cvv|api key|secret|token|card number|account number|ssn|aadhaar|pan number)\b", re.IGNORECASE)
LONG_NUMBER_PATTERN = re.compile(r"\d(?:[ -]?\d){5,}")
EVERYTHING_WORDS = {"everything", "all", "all of it"}


def split_memory_updates(reply_text: str) -> tuple[str, list[str], list[str]]:
    """Returns the reply without its memory tags, the facts to remember and the things to forget."""
    facts_to_remember = [fact.strip() for fact in REMEMBER_TAG_PATTERN.findall(reply_text) if fact.strip()]
    things_to_forget = [thing.strip() for thing in FORGET_TAG_PATTERN.findall(reply_text) if thing.strip()]
    text_without_tags = FORGET_TAG_PATTERN.sub("", REMEMBER_TAG_PATTERN.sub("", reply_text))
    return text_without_tags.strip(), facts_to_remember, things_to_forget


def split_write_request(reply_text: str) -> tuple[str, str | None]:
    """Returns the reply without its <write> tag and the text to put into the user's app, if any."""
    drafts = [draft.strip() for draft in WRITE_TAG_PATTERN.findall(reply_text) if draft.strip()]
    return WRITE_TAG_PATTERN.sub("", reply_text).strip(), (drafts[-1] if drafts else None)


def is_safe_to_remember(fact: str) -> bool:
    return not SENSITIVE_WORDS_PATTERN.search(fact) and not LONG_NUMBER_PATTERN.search(fact)


def _normalized(text: str) -> str:
    return " ".join(text.lower().split())


class UserMemory:
    def __init__(self, memory_file_path: Path, recent_conversation_file_path: Path) -> None:
        self.memory_file_path = memory_file_path
        self.recent_conversation_file_path = recent_conversation_file_path

    def read_facts(self) -> list[str]:
        try:
            lines = self.memory_file_path.read_text("utf-8").splitlines()
        except OSError:
            return []
        return [line.removeprefix("- ").strip() for line in lines if line.strip() and not line.startswith("#")]

    def _write_facts(self, facts: list[str]) -> None:
        try:
            self.memory_file_path.parent.mkdir(parents=True, exist_ok=True)
            self.memory_file_path.write_text(MEMORY_FILE_HEADING + "".join(f"- {fact}\n" for fact in facts), "utf-8")
        except OSError as error:
            logger.warning("Could not save memory (%s)", type(error).__name__)

    def apply_updates(self, facts_to_remember: list[str], things_to_forget: list[str]) -> None:
        if not facts_to_remember and not things_to_forget:
            return
        facts = self.read_facts()
        for thing_to_forget in things_to_forget:
            if _normalized(thing_to_forget) in EVERYTHING_WORDS:
                self.forget_everything()
                facts = []
                continue
            forget_words = _normalized(thing_to_forget).split()
            facts = [fact for fact in facts if not all(word in _normalized(fact) for word in forget_words)]
        for fact in facts_to_remember:
            fact = " ".join(fact.split())[:MAXIMUM_FACT_CHARACTERS]
            if not is_safe_to_remember(fact):
                logger.info("Memory: not keeping something that looks sensitive")
                continue
            if _normalized(fact) not in {_normalized(known_fact) for known_fact in facts}:
                facts.append(fact)
        # The newest facts matter most, so the oldest go first when it fills up.
        self._write_facts(facts[-MAXIMUM_REMEMBERED_FACTS:])
        logger.info("Memory: %d fact(s) now", min(len(facts), MAXIMUM_REMEMBERED_FACTS))

    def describe_for_claude(self) -> str | None:
        facts = self.read_facts()
        if not facts:
            return None
        return "what you remember about the user from earlier: " + "; ".join(facts)

    def ensure_memory_file_exists(self) -> Path:
        """So the user can open it to read or edit it, even before anything has been remembered."""
        if not self.memory_file_path.exists():
            self._write_facts([])
        return self.memory_file_path

    def forget_everything(self) -> None:
        for file_path in (self.memory_file_path, self.recent_conversation_file_path):
            try:
                file_path.unlink(missing_ok=True)
            except OSError as error:
                logger.warning("Could not delete local memory data (%s)", type(error).__name__)

    def save_recent_conversation(self, exchanges: list[tuple[str, str]], now: float | None = None) -> None:
        """Words only; screenshots are never written to disk."""
        try:
            self.recent_conversation_file_path.parent.mkdir(parents=True, exist_ok=True)
            self.recent_conversation_file_path.write_text(
                json.dumps({"savedAt": now if now is not None else time.time(), "exchanges": exchanges}), "utf-8"
            )
        except OSError as error:
            logger.warning("Could not save the recent conversation (%s)", type(error).__name__)

    def load_recent_conversation(self, now: float | None = None) -> list[tuple[str, str]]:
        try:
            saved = json.loads(self.recent_conversation_file_path.read_text("utf-8"))
            if (now if now is not None else time.time()) - saved["savedAt"] > RECENT_CONVERSATION_MAX_AGE_SECONDS:
                return []
            return [(str(user_words), str(spooky_words)) for user_words, spooky_words in saved["exchanges"]]
        except (OSError, ValueError, KeyError, TypeError):
            return []
