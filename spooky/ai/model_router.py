"""
Picks the Claude model for each question, as HeyClicky's router does: quick
questions go to the fast model, anything about the screen or that asks to go
deeper goes to the smarter one. The user never has to choose.

The rule leans towards the smarter model: a quick question sent there is only
a little slower, but a screen question sent to the fast model can point or
draw in the wrong place. So the fast model only gets short questions with no
sign of the screen in them ("what's the capital of peru", "how many grams in
an ounce").
"""

import re

AUTO_MODEL_CHOICE = "auto"
FAST_MODEL = "claude-haiku-5-5"
DEEP_MODEL = "claude-sonnet-5-5"

# Longer questions are usually explanations or multi-part asks.
MOST_WORDS_FOR_A_QUICK_QUESTION = 12

# Words that point at something on screen, ask how to do something there, or ask for depth.
WORDS_THAT_NEED_THE_DEEP_MODEL = {
    # the screen
    "this", "that", "these", "those", "here", "there", "screen", "page", "window", "tab", "app",
    "button", "menu", "icon", "link", "image", "picture", "chart", "graph", "table", "code",
    "error", "file", "folder", "settings", "setting", "it", "its", "it's", "see", "seeing",
    "showing", "shown", "open", "opened", "left", "click", "clicked", "type", "select",
    # doing something
    "where", "find", "show", "point", "guide", "walk", "help", "fix", "change", "set",
    "install", "turn", "enable", "disable", "continue", "next",
    # depth
    "explain", "why", "draw", "compare", "difference", "detail", "detailed", "deeper", "deep",
    "step", "steps", "understand", "solve", "debug", "review", "summarize", "summarise", "read",
}

# "how many grams in an ounce" is quick; "how do i ..." is a task on screen.
HOW_TO_PATTERN = re.compile(r"\bhow (do|does|did|can|could|would|should|to|is|are)\b")
_WORD_PATTERN = re.compile(r"[a-z']+")


def choose_model_for_question(question: str, selected_model_choice: str, is_walkthrough_step: bool = False) -> str:
    """The model to answer with. A specific model picked in the panel always wins over auto."""
    if selected_model_choice != AUTO_MODEL_CHOICE:
        return selected_model_choice
    if is_walkthrough_step:
        # Each step points at the exact control to click.
        return DEEP_MODEL
    return FAST_MODEL if is_quick_question(question) else DEEP_MODEL


def is_quick_question(question: str) -> bool:
    lowercase_question = question.lower()
    words = _WORD_PATTERN.findall(lowercase_question)
    if not words or len(words) > MOST_WORDS_FOR_A_QUICK_QUESTION or HOW_TO_PATTERN.search(lowercase_question):
        return False
    return not any(word in WORDS_THAT_NEED_THE_DEEP_MODEL for word in words)
