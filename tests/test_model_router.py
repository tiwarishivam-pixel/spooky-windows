from spooky.ai.model_router import AUTO_MODEL_CHOICE, DEEP_MODEL, FAST_MODEL, choose_model_for_question


def test_quick_general_questions_go_to_the_fast_model():
    for question in ["what's the capital of peru", "how many grams in an ounce?", "who wrote hamlet", "what's 15 times 12"]:
        assert choose_model_for_question(question, AUTO_MODEL_CHOICE) == FAST_MODEL, question


def test_screen_and_how_to_questions_go_to_the_deep_model():
    for question in [
        "what is this?",
        "where's the save button",
        "how do i turn on dark mode",
        "explain the chart",
        "why does this code fail",
        "and what about that one",
        "what did the page i just left say",
    ]:
        assert choose_model_for_question(question, AUTO_MODEL_CHOICE) == DEEP_MODEL, question


def test_long_questions_go_to_the_deep_model():
    question = "tell me about the history of the roman empire and its fall and what came after"
    assert choose_model_for_question(question, AUTO_MODEL_CHOICE) == DEEP_MODEL


def test_walkthrough_steps_always_use_the_deep_model():
    assert choose_model_for_question("who wrote hamlet", AUTO_MODEL_CHOICE, is_walkthrough_step=True) == DEEP_MODEL


def test_a_model_picked_by_hand_always_wins():
    assert choose_model_for_question("explain this chart", FAST_MODEL) == FAST_MODEL
    assert choose_model_for_question("who wrote hamlet", DEEP_MODEL) == DEEP_MODEL
