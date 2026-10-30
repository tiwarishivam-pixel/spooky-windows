import pytest

from spooky.ai.app_teaching_notes import ALL_APP_TEACHING_NOTES, find_app_teaching_notes
from spooky.ai.claude_vision_client import build_request_messages


@pytest.mark.parametrize(
    "process_name, window_title, expected_app",
    [
        ("EXCEL.EXE", "Budget.xlsx - Excel", "Microsoft Excel"),
        ("WINWORD.EXE", "Report.docx - Word", "Microsoft Word"),
        ("olk.exe", "Inbox - me@example.com - Outlook", "Microsoft Outlook"),
        ("explorer.exe", "Downloads", "File Explorer"),
        ("ApplicationFrameHost.exe", "Settings", "Windows Settings"),
        ("chrome.exe", "Inbox (3) - me@gmail.com - Gmail - Google Chrome", "Gmail"),
        ("chrome.exe", "Budget - Google Sheets - Google Chrome", "Google Sheets"),
        ("msedge.exe", "Budget - Google Sheets - Personal - Microsoft Edge", "Google Sheets"),
        ("msedge.exe", "Budget - Google Sheets and 3 more pages - Work - Microsoft Edge", "Google Sheets"),
        ("firefox.exe", "How to cook rice - YouTube — Mozilla Firefox", "YouTube"),
        ("chrome.exe", "GitHub - owner/repo: a thing - Google Chrome", "GitHub"),
        ("chrome.exe", "Issues · owner/repo · GitHub - Google Chrome", "GitHub"),
    ],
)
def test_the_app_in_front_finds_its_notes(process_name, window_title, expected_app):
    assert find_app_teaching_notes(process_name, window_title).app_name == expected_app


def test_searching_for_a_site_is_not_being_on_it():
    assert find_app_teaching_notes("chrome.exe", "gmail - Google Search - Google Chrome").app_name == "a web browser"


def test_a_browser_on_an_unknown_site_gets_the_browser_notes():
    assert find_app_teaching_notes("msedge.exe", "Some blog - Microsoft Edge").app_name == "a web browser"


def test_unknown_apps_get_nothing():
    assert find_app_teaching_notes("somegame.exe", "My Game") is None
    assert find_app_teaching_notes("ApplicationFrameHost.exe", "Calculator") is None


def test_every_app_can_be_found_and_is_short():
    for app_notes in ALL_APP_TEACHING_NOTES:
        assert app_notes.process_names or app_notes.site_names or app_notes.store_app_titles, app_notes.app_name
        assert len(app_notes.notes.split()) < 120, app_notes.app_name


def test_process_and_site_names_are_lowercase_so_they_can_match():
    for app_notes in ALL_APP_TEACHING_NOTES:
        for name in app_notes.process_names + app_notes.site_names + app_notes.site_title_prefixes + app_notes.store_app_titles:
            assert name == name.lower()


def test_notes_go_just_before_the_question():
    content_blocks = build_request_messages([], [], "how do i freeze the top row", "now", ("what you remember", "notes on excel"))[-1]["content"]
    assert [block["text"] for block in content_blocks] == ["user's local date and time: now", "what you remember", "notes on excel", "how do i freeze the top row"]


def test_no_notes_no_extra_block():
    content_blocks = build_request_messages([], [], "hello", "now")[-1]["content"]
    assert len(content_blocks) == 2
