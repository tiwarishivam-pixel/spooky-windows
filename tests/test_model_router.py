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
    "question",
    [
        "what's the capital of peru",
        "how many grams in an ounce?",
        "who wrote hamlet",
        "what's 15 times 12",
        "tell me a joke",
        "thanks",
    ],
)
def test_quick_general_questions_go_to_the_fast_model(question):
    model_route = route_question(question, AUTO_MODEL_CHOICE, "low")
    assert model_route.model == FAST_MODEL
    assert model_route.effort == "low"


@pytest.mark.parametrize(
    "question",
    [
        "what is this?",
        "where's the save button",
        "how do i turn on dark mode",
        "How do I change the font in Word?",
        "explain the chart",
        "why does this code fail",
        "and what about that one",
        "what did the page i just left say",
        "walk me through setting up dark mode",
    ],
)
def test_screen_and_how_to_questions_go_to_the_deep_model(question):
    model_route = route_question(question, AUTO_MODEL_CHOICE, "low")
    assert model_route.model == DEEP_MODEL
    assert model_route.effort == "low"


def test_asking_for_detail_also_raises_the_effort():
    model_route = route_question("tell me about black holes in detail", AUTO_MODEL_CHOICE, "low")
    assert model_route.model == DEEP_MODEL
    assert model_route.effort == DEEP_DIVE_EFFORT


def test_long_questions_go_to_the_deep_model():
    question = "tell me about the history of the roman empire and its fall and what came after"
    assert route_question(question, AUTO_MODEL_CHOICE, "low").model == DEEP_MODEL


def test_a_short_follow_up_stays_on_the_deep_model_for_a_while():
    assert route_question("and the second one", AUTO_MODEL_CHOICE, "low", 20.0).model == DEEP_MODEL
    assert route_question("and the second one", AUTO_MODEL_CHOICE, "low", 300.0).model == FAST_MODEL
    assert route_question("and the second one", AUTO_MODEL_CHOICE, "low", None).model == FAST_MODEL


def test_a_model_picked_by_hand_always_wins():
    assert route_question("explain this chart", FAST_MODEL, "low").model == FAST_MODEL
    assert route_question("who wrote hamlet", DEEP_MODEL, "low").model == DEEP_MODEL
    assert route_question("who wrote hamlet", DEEP_MODEL, "low").reason == "chosen in the panel"


def test_pointing_checks_and_walkthrough_steps_use_the_deep_model_on_auto():
    assert model_for_pointing_checks(AUTO_MODEL_CHOICE) == DEEP_MODEL
    assert model_for_pointing_checks(FAST_MODEL) == FAST_MODEL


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
