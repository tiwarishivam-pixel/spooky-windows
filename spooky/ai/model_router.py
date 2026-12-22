"""
Picks the Claude model for each normal question. Users can choose Haiku,
Sonnet or Auto. Tasks and pointing checks always
use Sonnet, regardless of the normal-question picker.

The rule leans towards the smarter model: a quick question sent there is only
a little slower, but a screen question sent to the fast model can point or
draw in the wrong place. So the fast model only gets short questions with no
sign of the screen in them ("what's the capital of peru", "how many grams in
an ounce").

Measured on Spooky's real prompt and a screenshot (Oct 2026), Haiku 5.5 was
not faster to its first word than Sonnet 5.5 (both about 1 to 2.5 s), so the
gain from routing is cost: a Haiku answer costs about a twentieth of a Sonnet
one. The rules are plain word checks, so routing adds no time and no request.
"""

import re
from dataclasses import dataclass

AUTO_MODEL_CHOICE = "auto"
FAST_MODEL = "claude-haiku-5-5"
DEEP_MODEL = "claude-sonnet-5-5"

# Asking for more thought also raises the effort, not just the model.
DEEP_DIVE_EFFORT = "medium"

# Longer questions are usually explanations or multi-part asks.
MOST_WORDS_FOR_A_QUICK_QUESTION = 12
# "and the second one?" right after a deeper answer is about the same screen.
FOLLOW_UP_WINDOW_SECONDS = 90.0

# Words that point at something on screen, ask how to do something there, or ask for depth.
WORDS_THAT_NEED_THE_DEEP_MODEL = {
    # the screen
    "this", "that", "these", "those", "here", "there", "screen", "page", "window", "tab", "app",
    "button", "menu", "icon", "link", "image", "picture", "photo", "video", "chart", "graph", "table",
    "code", "line", "error", "message", "email", "file", "folder", "document", "doc", "website", "site",
    "settings", "setting", "option", "it", "its", "it's", "see", "seeing", "look", "showing", "shown",
    "open", "opened", "left", "click", "clicked", "type", "select", "selected", "highlighted", "cursor",
    # doing something
    "where", "find", "show", "point", "guide", "walk", "help", "teach", "fix", "change", "set",
    "install", "turn", "enable", "disable", "continue", "next",
    # writing for them, from what's on screen
    "write", "reply", "respond", "draft", "compose",
    # depth
    "explain", "why", "draw", "learn", "whiteboard", "diagram", "illustrate", "sikhao",
    "model", "molecule", "turbojet", "cutaway", "visualize", "visualise", "sketch", "plot", "trace", "flowchart",
    "compare", "difference", "detail", "detailed", "deeper", "deep",
    "step", "steps", "understand", "solve", "debug", "review", "summarize", "summarise", "read",
    # Romanized Hindi screen references and requests for guidance.
    "yeh", "ye", "isko", "isme", "ismein", "yaha", "yahan", "kidhar", "kaha", "kahan", "kaise",
    "samjha", "samjhao", "samjhaao", "dikhao", "batao", "agla", "agli", "dabau",
}

# "how many grams in an ounce" is quick; "how do i ..." is a task on screen.
HOW_TO_PATTERN = re.compile(r"\bhow (do|does|did|can|could|would|should|to|is|are)\b")
# Asking for more thought: the deeper model at a higher effort.
DEEP_DIVE_PATTERN = re.compile(
    r"\b(go deeper|in (more )?detail|in depth|detailed|thoroughly|think (hard|carefully|it through)|"
    r"step by step|break it down|deep dive|detail (?:me|mein)|vistaar se)\b|विस्तार से|डिटेल में"
)
_WORD_PATTERN = re.compile(r"[a-z']+")


@dataclass(frozen=True)
class ModelRoute:
    model: str
    effort: str
    reason: str

    @property
    def is_deep(self) -> bool:
        return self.model == DEEP_MODEL


def model_for_pointing_checks(selected_model_choice: str) -> str:
    """Point checks and guided tasks always use Sonnet; the picker applies to normal questions only."""
    return DEEP_MODEL


def route_question(
    question: str,
    selected_model_choice: str,
    default_effort: str,
    seconds_since_last_deep_question: float | None = None,
    user_drew_on_screen: bool = False,
) -> ModelRoute:
    """The model and effort to answer with. A specific model picked in the panel always wins over auto."""
    if selected_model_choice != AUTO_MODEL_CHOICE:
        return ModelRoute(model=selected_model_choice, effort=default_effort, reason="chosen in the panel")

    lowercase_question = question.lower().replace("’", "'")
    words = _WORD_PATTERN.findall(lowercase_question)
    if user_drew_on_screen:
        # Whatever the words, they mean the thing they just circled.
        return ModelRoute(model=DEEP_MODEL, effort=default_effort, reason="drew on the screen while asking")
    if DEEP_DIVE_PATTERN.search(lowercase_question):
        return ModelRoute(model=DEEP_MODEL, effort=DEEP_DIVE_EFFORT, reason="asked for detail")
    # Transcripts like "ये क्या है" often include just two English words,
    # the wake phrase. They mustn't look like quick English questions.
    if re.search(r"[\u0900-\u097f]", lowercase_question):
        return ModelRoute(model=DEEP_MODEL, effort=default_effort, reason="Devanagari or mixed-language question")
    if HOW_TO_PATTERN.search(lowercase_question) or any(word in WORDS_THAT_NEED_THE_DEEP_MODEL for word in words):
        return ModelRoute(model=DEEP_MODEL, effort=default_effort, reason="about the screen or how to do something")
    if len(words) > MOST_WORDS_FOR_A_QUICK_QUESTION:
        return ModelRoute(model=DEEP_MODEL, effort=default_effort, reason="long question")
    if seconds_since_last_deep_question is not None and seconds_since_last_deep_question < FOLLOW_UP_WINDOW_SECONDS:
        return ModelRoute(model=DEEP_MODEL, effort=default_effort, reason="follow-up to a deeper answer")
    if not words:
        return ModelRoute(model=DEEP_MODEL, effort=default_effort, reason="no english words to judge by")
    return ModelRoute(model=FAST_MODEL, effort=default_effort, reason="quick general question")
