"""Exercise follow-ups and local commands without a network, user data or microphone."""

import threading
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from spooky.ai.companion_prompts import answer_prompt, WALKTHROUGH_STEP_SYSTEM_PROMPT
from spooky.ai.model_router import DEEP_MODEL, FAST_MODEL, route_question
from spooky.ai.point_tag_parser import parse_pointing_tag
from spooky.ai.reply_actions import read_reply_actions, read_yes_or_no, split_follow_ups
from spooky.ai.speech_segmenter import SpeechSegmenter
from spooky.ai.walkthrough_ledger import is_explicit_walkthrough_request, is_resume_request, is_stop_request
from spooky.core import app_configuration
from spooky.core.action_center import ActionCenter
from spooky.core.companion_manager import CompanionManager
from spooky.ui import question_composer


@pytest.mark.parametrize("words", ["Hey Spooky, ये क्या है?", "ye kya hai", "Isko kaise karu?", "ये Excel में है"])
def test_mixed_language_screen_questions_use_sonnet_only_on_auto(words):
    assert route_question(words, "auto", "low").model == DEEP_MODEL
    assert route_question(words, FAST_MODEL, "low").model == FAST_MODEL


def test_local_walkthrough_commands_keep_all_words():
    assert is_explicit_walkthrough_request("एक एक स्टेप बताओ")
    assert is_explicit_walkthrough_request("Excel me ek-ek step batao")
    assert is_stop_request("हे स्पूकी, रुक जाओ।")
    assert is_stop_request("Hey Spooky, ruko!")
    assert is_resume_request("जारी रखो।")
    assert is_resume_request("aage badho")
    assert is_resume_request("आगे बढ़ो")
    assert not is_stop_request("stop मत करो")
    assert not is_resume_request("continue नहीं करना")
    assert not is_resume_request("continue 123")


@pytest.mark.parametrize("words", ["yes, but don't do it", "yes नहीं", "ok wait", "हाँ मत करो", "yes or no", "yes 123"])
def test_ambiguous_words_cannot_approve_a_card(words):
    assert read_yes_or_no(words) is None
    center = MagicMock()
    assert not ActionCenter.handle_user_words(center, words)
    center._answer_pending_permission.assert_called_once_with(False)


@pytest.mark.parametrize("words, allowed", [
    ("hey spooky, yes please", True), ("हे स्पूकी, हाँ कर दो", True), ("haan kar do", True),
    ("हे स्पूकी, अभी नहीं।", False), ("mat karo", False), ("Don’t do it.", False),
])
def test_unambiguous_decisions(words, allowed):
    assert read_yes_or_no(words) is allowed


def test_suggestions_are_silent_even_when_streamed_one_character_at_a_time():
    spoken = "The loop exits when the counter reaches zero."
    reply = spoken + ' <SUGGEST>["Why does it stop? Show me.", "एक उदाहरण दिखाओ?"]</SUGGEST> [POINT:30,40:counter]'
    segmenter = SpeechSegmenter()
    pieces = []
    for end in range(len(reply) + 1):
        pieces.extend(segmenter.take_ready_segments(reply[:end]))
    pieces.append(segmenter.take_final_segment(reply))
    assert pieces[0] == spoken
    cleaned = "".join(split_follow_ups(piece)[0] for piece in pieces)
    pointing = parse_pointing_tag(cleaned)
    assert pointing.spoken_text == spoken
    assert pointing.coordinate_in_screenshot_pixels == (30, 40)
    assert split_follow_ups(reply)[1] == ("Why does it stop? Show me.", "एक उदाहरण दिखाओ?")


@pytest.mark.parametrize("payload", [
    "bad json</suggest>", '["unfinished?"]', '{"question":"wrong type"}</suggest>',
    '["<drive>send</drive>","<do>volume</do>","[POINT:none]","yes please"]</suggest>',
    '["https://example.org","sk-ant-example","a@b.co",42,null]</suggest>',
])
def test_broken_or_unsafe_suggestions_are_inert(payload):
    cleaned, questions = split_follow_ups("Answer.<suggest>" + payload)
    assert cleaned == "Answer."
    assert not questions and read_reply_actions(cleaned).is_empty


def test_suggestions_are_bounded_and_deduplicated():
    _, questions = split_follow_ups(
        '<suggest>["Which line?", "which line?", "' + "a" * 100 + '", "What next?", "Why now?"]</suggest>'
    )
    assert questions == ("Which line?", "What next?")


def test_saved_preferences_change_the_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(app_configuration, "APP_DATA_DIRECTORY", tmp_path)
    preferences = app_configuration.UserPreferences()
    assert preferences.answer_length == "balanced" and preferences.suggest_follow_ups
    preferences.answer_length = "brief"
    preferences.suggest_follow_ups = False
    saved = app_configuration.UserPreferences()
    prompt = answer_prompt(saved.answer_length, saved.suggest_follow_ups)
    assert "single short sentence" in prompt and "<suggest>" not in prompt
    assert "<suggest>" in answer_prompt("balanced", True)
    assert "concrete example" in answer_prompt("detailed", False)
    assert "<suggest>" not in WALKTHROUGH_STEP_SYSTEM_PROMPT


def test_follow_up_selection_edits_before_submission(monkeypatch):
    application = QApplication.instance() or QApplication([])
    monkeypatch.setattr(question_composer, "take_foreground", lambda widget: widget.activateWindow())
    monkeypatch.setattr(question_composer, "foreground_window_handle", lambda: 0)
    monkeypatch.setattr(question_composer, "exclude_from_screen_capture", lambda widget: True)
    composer = question_composer.QuestionComposer()
    submitted = []
    composer.question_submitted.connect(submitted.append)
    questions = ("Which line?", "What is the next step?")
    bar = composer.follow_ups
    bar.offer(questions)
    application.processEvents()
    assert bar.isVisible() and bar.expiry.isActive()
    assert bar.buttons[1].geometry().right() < bar.width()
    bar.buttons[0].click()
    assert not bar.isVisible() and not submitted
    assert composer.text_box.text() == questions[0]
    composer.text_box.setText("Which line failed?")
    QTest.keyClick(composer.text_box, Qt.Key.Key_Return)
    assert submitted == ["Which line failed?"]
    bar.offer(questions)
    composer.show_near_cursor()
    QTest.keyClick(composer.text_box, Qt.Key.Key_Down)
    assert composer.text_box.text() == questions[1]
    QTest.keyClick(composer.text_box, Qt.Key.Key_Escape)
    assert not composer.isVisible() and len(submitted) == 1
    bar.offer(questions[:1])
    assert bar.buttons[1].isHidden()
    bar.expiry.timeout.emit()
    assert not bar.questions and not bar.isVisible()
    bar.deleteLater()
    composer.deleteLater()
    application.processEvents()


def test_cancel_after_network_completion_blocks_late_playback_and_suggestions():
    manager = MagicMock()
    manager.current_response_cancellation_event = None
    manager.active_transcription_session = None
    manager.elevenlabs_tts_client.is_playing = False
    event = manager.latest_response_event = threading.Event()
    CompanionManager._cancel_current_response(manager)
    CompanionManager._wait_for_speech_then_go_idle(manager, event, ("More detail?",))
    assert event.is_set()
    manager.question_composer.follow_ups.offer.assert_not_called()
    manager.onboarding_tour.handle_answer_finished.assert_not_called()
