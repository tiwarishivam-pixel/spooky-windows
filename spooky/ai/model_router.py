"""
Picks the Claude model for each question, the way HeyClicky's router does:
questions about the screen, how-to questions and asks for detail go to the
deeper model; quick general questions go to the fast one.

Measured on Spooky's real prompt and a screenshot (Oct 2026), Haiku 5.5 was
not faster to its first word than Sonnet 5.5 (both about 1 to 2.5 s), so the
reason to route is cost: a Haiku answer costs about a twentieth of a Sonnet
one. The rules are plain word checks, so routing adds no time and no request.
"""

import re
from dataclasses import dataclass

AUTO_MODEL_CHOICE = "auto"
FAST_MODEL = "claude-haiku-5-5"
DEEP_MODEL = "claude-sonnet-5-5"

# Asking for more thought also raises the effort, not just the model.
DEEP_DIVE_EFFORT = "medium"

# A question this long is usually a real task, not a quick lookup.
LONG_QUESTION_WORD_COUNT = 25
# "and that one?" right after a deep answer is about the same screen.
SHORT_FOLLOW_UP_WORD_COUNT = 8
FOLLOW_UP_WINDOW_SECONDS = 90.0

DEEP_DIVE_PATTERN = re.compile(
    r"\b(go deeper|in (more )?detail|in depth|detailed|thoroughly|think (hard|carefully|it through)|"
    r"step by step|break it down|deep dive)\b"
)
# Words that point at something on the screen or ask to be shown or taught.
SCREEN_OR_TEACHING_PATTERN = re.compile(
    r"\b(this|that|these|those|here|there|screen|page|window|tab|button|menu|click|icon|cursor|"
    r"highlighted|selected|see|look|showing|shown|open|app|website|site|file|folder|document|doc|"
    r"error|message|email|code|line|chart|graph|table|picture|image|photo|video|setting|settings|option|"
    r"where|explain|why|how do i|how can i|how to|how does|walk me through|show me|teach me|help me|"
    r"what's wrong|fix|draw|point)\b"
)


@dataclass(frozen=True)
class ModelRoute:
    model: str
    effort: str
    reason: str

    @property
    def is_deep(self) -> bool:
        return self.model == DEEP_MODEL


def model_for_pointing_checks(selected_model: str) -> str:
    """The zoomed-in pointing check needs the sharper eye, so "auto" means the deep model there."""
    return DEEP_MODEL if selected_model == AUTO_MODEL_CHOICE else selected_model


def route_question(
    transcript: str,
    selected_model: str,
    default_effort: str,
    seconds_since_last_deep_answer: float | None = None,
) -> ModelRoute:
    if selected_model != AUTO_MODEL_CHOICE:
        return ModelRoute(model=selected_model, effort=default_effort, reason="chosen in the panel")

    normalized_transcript = " ".join(transcript.lower().replace("’", "'").split())
    word_count = len(normalized_transcript.split())

    if DEEP_DIVE_PATTERN.search(normalized_transcript):
        return ModelRoute(model=DEEP_MODEL, effort=DEEP_DIVE_EFFORT, reason="asked for detail")
    if SCREEN_OR_TEACHING_PATTERN.search(normalized_transcript):
        return ModelRoute(model=DEEP_MODEL, effort=default_effort, reason="about the screen or how to do something")
    if word_count > LONG_QUESTION_WORD_COUNT:
        return ModelRoute(model=DEEP_MODEL, effort=default_effort, reason="long question")
    if (
        seconds_since_last_deep_answer is not None
        and seconds_since_last_deep_answer < FOLLOW_UP_WINDOW_SECONDS
        and word_count <= SHORT_FOLLOW_UP_WORD_COUNT
    ):
        return ModelRoute(model=DEEP_MODEL, effort=default_effort, reason="follow-up to a deeper answer")
    return ModelRoute(model=FAST_MODEL, effort=default_effort, reason="quick general question")
