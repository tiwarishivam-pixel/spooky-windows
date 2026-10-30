import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from spooky.ui.captions_window import (  # noqa: E402
    CHARACTERS_PER_LINE,
    LINES_PER_PAGE,
    CaptionLine,
    page_at_offset,
    spoken_length_of_line,
    split_into_caption_pages,
)
from spooky.ui.question_composer import COMPOSER_HEIGHT, COMPOSER_WIDTH, composer_position  # noqa: E402
from spooky.voice.elevenlabs_tts_client import SpeechTiming  # noqa: E402
from spooky.voice.push_to_talk_shortcut_monitor import TripleTapDetector  # noqa: E402

LONG_TEXT = (
    "the settings button is up in the top right corner of the window, and once you click it you'll "
    "see a list of options down the left side where you can change how the whole app looks and behaves."
)


def test_pages_keep_whole_words_and_every_word():
    pages = split_into_caption_pages(LONG_TEXT)
    lines = [line for page in pages for line in page]
    assert all(len(line.text) <= CHARACTERS_PER_LINE for line in lines)
    assert all(len(page) <= LINES_PER_PAGE for page in pages)
    assert " ".join(line.text for line in lines) == LONG_TEXT


def test_each_line_knows_where_it_starts():
    for page in split_into_caption_pages(LONG_TEXT):
        for line in page:
            assert LONG_TEXT[line.start_offset : line.start_offset + len(line.text)] == line.text


def test_empty_text_has_no_pages():
    assert split_into_caption_pages("   ") == []


def test_the_page_follows_the_voice():
    pages = split_into_caption_pages(LONG_TEXT)
    assert page_at_offset(pages, 0) is pages[0]
    assert page_at_offset(pages, pages[1][0].start_offset) is pages[1]
    assert page_at_offset(pages, len(LONG_TEXT)) is pages[-1]


def test_spoken_part_rounds_up_to_the_end_of_the_word():
    line = CaptionLine(start_offset=10, text="click the button")
    assert spoken_length_of_line(line, 5) == 0
    assert spoken_length_of_line(line, 12) == len("click")
    assert spoken_length_of_line(line, 18) == len("click the")
    assert spoken_length_of_line(line, 40) == len(line.text)


def test_character_offset_uses_the_real_timings():
    timing = SpeechTiming(playback_start_time=100.0, duration_seconds=2.0, text_length=4, character_start_seconds=(0.0, 0.5, 1.0, 1.5))
    assert timing.character_offset_at(99.0) == 0
    assert timing.character_offset_at(100.6) == 2
    assert timing.character_offset_at(103.0) == 4


def test_character_offset_is_estimated_without_timings():
    timing = SpeechTiming(playback_start_time=100.0, duration_seconds=2.0, text_length=100, character_start_seconds=())
    assert timing.character_offset_at(101.0) == 50


def _tap(detector, press_time, release_time):
    detector.handle_tap_key_pressed(press_time)
    return detector.handle_tap_key_released(release_time)


def test_two_quick_taps_are_a_double_tap_once_settled():
    detector = TripleTapDetector()
    _tap(detector, 0.0, 0.1)
    assert detector.last_release_time_if_two_taps is None
    _tap(detector, 0.25, 0.35)
    assert detector.take_settled_double_tap(detector.last_release_time_if_two_taps) is True
    assert detector.tap_release_times == []


def test_a_third_tap_means_hands_free_not_the_text_box():
    detector = TripleTapDetector()
    _tap(detector, 0.0, 0.1)
    _tap(detector, 0.25, 0.35)
    second_release = detector.last_release_time_if_two_taps
    assert _tap(detector, 0.5, 0.6) is True
    assert detector.take_settled_double_tap(second_release) is False


def test_a_third_tap_in_progress_blocks_the_double_tap():
    detector = TripleTapDetector()
    _tap(detector, 0.0, 0.1)
    _tap(detector, 0.25, 0.35)
    second_release = detector.last_release_time_if_two_taps
    detector.handle_tap_key_pressed(0.5)
    assert detector.take_settled_double_tap(second_release) is False


def test_another_key_cancels_the_double_tap():
    detector = TripleTapDetector()
    _tap(detector, 0.0, 0.1)
    _tap(detector, 0.25, 0.35)
    second_release = detector.last_release_time_if_two_taps
    detector.handle_other_key_pressed()
    assert detector.take_settled_double_tap(second_release) is False


def test_slow_taps_are_not_a_double_tap():
    detector = TripleTapDetector()
    _tap(detector, 0.0, 0.1)
    _tap(detector, 0.6, 0.7)
    assert detector.take_settled_double_tap(detector.last_release_time_if_two_taps) is False


def test_composer_stays_on_the_screen():
    assert composer_position(100, 100, 0, 0, 1920, 1040) == (116, 116)
    near_corner_x, near_corner_y = composer_position(1900, 1030, 0, 0, 1920, 1040)
    assert near_corner_x + COMPOSER_WIDTH <= 1920
    assert near_corner_y + COMPOSER_HEIGHT <= 1040


def test_microphone_names_cut_off_by_windows_are_tidied():
    from spooky.ui.companion_panel_window import tidy_microphone_name

    assert tidy_microphone_name("Microphone Array (Intel® Smart ") == "Microphone Array"
    assert tidy_microphone_name("Headset (Boult Audio Airbass)") == "Headset (Boult Audio Airbass)"
    assert tidy_microphone_name("USB Mic") == "USB Mic"
