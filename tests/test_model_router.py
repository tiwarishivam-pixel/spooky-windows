import pytest

from spooky.ai.model_router import (
    AUTO_MODEL_CHOICE,
    DEEP_DIVE_EFFORT,
    DEEP_MODEL,
    FAST_MODEL,
    model_for_pointing_checks,
    route_question,
)
from spooky.core.response_timing import ResponseTiming


@pytest.mark.parametrize(
    "transcript",
    [
        "what's the capital of australia",
        "tell me a joke",
        "what time is it in tokyo",
        "how many grams in a pound",
        "thanks",
    ],
)
def test_quick_general_questions_go_to_the_fast_model(transcript):
    model_route = route_question(transcript, AUTO_MODEL_CHOICE, "low")
    assert model_route.model == FAST_MODEL
    assert model_route.effort == "low"


@pytest.mark.parametrize(
    "transcript",
    [
        "what does this button do",
        "where do I make a new note",
        "How do I change the font in Word?",
        "why is my code showing an error",
        "walk me through setting up dark mode",
        "can you explain that chart",
    ],
)
def test_questions_about_the_screen_or_how_to_go_to_the_deep_model(transcript):
    model_route = route_question(transcript, AUTO_MODEL_CHOICE, "low")
    assert model_route.model == DEEP_MODEL
    assert model_route.effort == "low"


def test_asking_for_detail_also_raises_the_effort():
    model_route = route_question("tell me about black holes in detail", AUTO_MODEL_CHOICE, "low")
    assert model_route.model == DEEP_MODEL
    assert model_route.effort == DEEP_DIVE_EFFORT


def test_a_long_question_goes_to_the_deep_model():
    long_question = " ".join(["word"] * 30)
    assert route_question(long_question, AUTO_MODEL_CHOICE, "low").model == DEEP_MODEL


def test_a_short_follow_up_stays_on_the_deep_model_for_a_while():
    assert route_question("and the second one", AUTO_MODEL_CHOICE, "low", 20.0).model == DEEP_MODEL
    assert route_question("and the second one", AUTO_MODEL_CHOICE, "low", 300.0).model == FAST_MODEL
    assert route_question("and the second one", AUTO_MODEL_CHOICE, "low", None).model == FAST_MODEL


def test_a_model_chosen_in_the_panel_is_always_used():
    model_route = route_question("what does this button do", "claude-haiku-5-5", "low")
    assert model_route.model == "claude-haiku-5-5"
    assert model_route.reason == "chosen in the panel"


def test_pointing_checks_use_the_deep_model_on_auto():
    assert model_for_pointing_checks(AUTO_MODEL_CHOICE) == DEEP_MODEL
    assert model_for_pointing_checks("claude-haiku-5-5") == "claude-haiku-5-5"


def test_first_word_line_splits_the_wait_into_stages():
    response_timing = ResponseTiming(question_finished_time=10.0, transcript_ready_time=10.5, response_start_time=10.5)
    response_timing.screenshot_ready_time = 10.6
    response_timing.note_first_text(11.8)
    response_timing.note_first_text(12.5)  # later chunks don't move it
    assert response_timing.note_first_audio(12.3) is True
    assert response_timing.note_first_audio(13.0) is False
    assert response_timing.describe_first_word() == (
        "First word 2.30 s after the question "
        "(transcript 0.50 s, screenshot 0.10 s, Claude 1.20 s to first text, voice 0.50 s)"
    )


def test_first_word_line_for_a_walkthrough_step_counts_from_the_request():
    response_timing = ResponseTiming(question_finished_time=None, transcript_ready_time=None, response_start_time=5.0)
    response_timing.screenshot_ready_time = 5.1
    response_timing.note_first_text(6.0)
    response_timing.note_first_audio(6.4)
    assert response_timing.describe_first_word().startswith("First word 1.40 s after the request (screenshot 0.10 s")
