import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from spooky.actions.text_insertion import should_type_rather_than_paste, tidy_text_for_target, utf16_code_units  # noqa: E402
from spooky.ai.dictation_cleanup import (  # noqa: E402
    choose_cleaned_text,
    is_faithful_cleanup,
    needs_ai_cleanup,
    remove_filler_words,
    without_em_dashes,
)
from spooky.ai.model_router import AUTO_MODEL_CHOICE, DEEP_MODEL, route_question  # noqa: E402
from spooky.ai.speech_segmenter import SpeechSegmenter  # noqa: E402
from spooky.ai.user_memory import split_write_request  # noqa: E402


def test_fillers_come_out_and_the_rest_stays():
    assert remove_filler_words("Um, I think we should, uh, meet on Monday.") == "I think we should, meet on Monday."
    assert remove_filler_words("Hmm") == ""
    # Words that only contain the sound stay.
    assert remove_filler_words("The umbrella is by the hummus.") == "The umbrella is by the hummus."


def test_only_self_corrections_need_claude():
    assert needs_ai_cleanup("Let's meet at three, no wait, at four.")
    assert needs_ai_cleanup("Send it to Priya, scratch that, send it to Sam.")
    assert not needs_ai_cleanup("Let's meet at four on Monday.")


def test_a_faithful_cleanup_is_used():
    original = "Let's meet at three, no wait, at four."
    assert is_faithful_cleanup(original, "Let's meet at four.")
    assert choose_cleaned_text(original, "Let's meet at four.") == "Let's meet at four."


def test_a_cleanup_with_invented_words_is_thrown_away():
    original = "Let's meet at three, no wait, at four."
    assert not is_faithful_cleanup(original, "Let's schedule our important meeting for four o'clock.")
    assert choose_cleaned_text(original, "Let's schedule our important meeting for four o'clock.") == original


def test_an_answer_instead_of_a_cleanup_is_thrown_away():
    original = "What's the capital of France, no wait, of Spain?"
    assert choose_cleaned_text(original, "The capital of Spain is Madrid.") == original


def test_empty_or_longer_results_are_thrown_away():
    assert not is_faithful_cleanup("hello there", "")
    assert not is_faithful_cleanup("hello there", "hello there hello there")


def test_hindi_is_handled():
    original = "मैं तीन बजे, नहीं रुको, चार बजे आऊँगा"
    assert is_faithful_cleanup(original, "मैं चार बजे आऊँगा")


def test_no_em_dashes():
    assert without_em_dashes("this — that") == "this, that"


def test_keystrokes_only_go_into_a_confirmed_field():
    assert should_type_rather_than_paste("hello", True, False)
    assert not should_type_rather_than_paste("hello", False, False)
    assert not should_type_rather_than_paste("hello", None, False)


def test_more_than_one_line_is_never_typed_because_enter_can_send():
    assert not should_type_rather_than_paste("hello\nthere", True, False)


def test_long_text_is_pasted():
    assert not should_type_rather_than_paste("word " * 400, True, False)


def test_terminals_never_get_a_line_break_that_could_run_something():
    text = tidy_text_for_target("rm -rf build\n  echo done\n", is_terminal=True)
    assert text == "rm -rf build echo done"
    assert should_type_rather_than_paste(text, None, True)
    assert tidy_text_for_target("line one\nline two", is_terminal=False) == "line one\nline two"


def test_emoji_are_pasted_because_apps_can_lose_their_order():
    assert not should_type_rather_than_paste("nice one 😀", True, False)
    assert not should_type_rather_than_paste("nice one 😀", None, True)
    # Hindi is ordinary text.
    assert should_type_rather_than_paste("नमस्ते दोस्त", True, False)


def test_emoji_become_two_units():
    assert utf16_code_units("a") == [0x61]
    assert utf16_code_units("😀") == [0xD83D, 0xDE00]
    assert utf16_code_units("हि") == [0x0939, 0x093F]


def test_the_write_tag_comes_out_of_the_reply():
    reply = "there you go, have a look. [POINT:none] <write>Sounds good,\nsee you Monday.</write>"
    spoken, text_to_write = split_write_request(reply)
    assert spoken == "there you go, have a look. [POINT:none]"
    assert text_to_write == "Sounds good,\nsee you Monday."
    assert split_write_request("plain answer") == ("plain answer", None)


def test_a_piece_is_never_cut_inside_a_write_tag():
    segmenter = SpeechSegmenter()
    reply = "there you go, have a good look at this one. <write>Dear Sam. I will come. Thanks.</write> more"
    assert segmenter.take_ready_segments(reply) == ["there you go, have a good look at this one."]


def test_asking_for_writing_goes_to_the_deep_model():
    assert route_question("reply saying yes", AUTO_MODEL_CHOICE, "low").model == DEEP_MODEL


class _FakeInvoker:
    def run_later(self, function):
        function()


def _insert_with_front_window(monkeypatch, front_window_handle, expected_window_handle):
    from types import SimpleNamespace

    import spooky.core.companion_manager as manager_module

    typed_texts, pasted_calls = [], []
    monkeypatch.setattr(manager_module, "foreground_window_handle", lambda: front_window_handle)
    monkeypatch.setattr(manager_module, "read_foreground_process_name_and_title", lambda: ("notepad.exe", "Untitled"))
    monkeypatch.setattr(manager_module, "is_text_field_focused", lambda process_name: True)
    monkeypatch.setattr(manager_module, "wait_for_modifier_keys_released", lambda: True)
    monkeypatch.setattr(manager_module, "type_text", lambda text: typed_texts.append(text) or True)
    fake_manager = SimpleNamespace(
        main_thread_invoker=_FakeInvoker(),
        _paste_text=lambda text, keep_on_clipboard, can_press_keys: pasted_calls.append((text, keep_on_clipboard, can_press_keys)),
    )
    manager_module.CompanionManager._insert_text_into_front_app(fake_manager, "hello there", expected_window_handle)
    return typed_texts, pasted_calls


def test_text_is_typed_when_the_window_is_still_in_front(monkeypatch):
    typed_texts, pasted_calls = _insert_with_front_window(monkeypatch, 100, 100)
    assert typed_texts == ["hello there"]
    assert pasted_calls == []


def test_no_keys_are_sent_if_the_user_moved_to_another_window(monkeypatch):
    typed_texts, pasted_calls = _insert_with_front_window(monkeypatch, 200, 100)
    assert typed_texts == []
    assert pasted_calls == [("hello there", True, False)]
