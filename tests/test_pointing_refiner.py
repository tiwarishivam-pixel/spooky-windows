from spooky.ai.pointing_refiner import (
    compute_crop_rectangle,
    find_control_named_like_label,
    find_nearest_control_named_like_label,
    find_small_control_containing_point,
    label_matches_control,
)
from spooky.screen.ui_automation_lookup import ControlUnderPoint

SCREEN_WIDTH, SCREEN_HEIGHT = 1920, 1080


def make_control(
    name: str, left: int = 0, top: int = 0, right: int = 50, bottom: int = 50, control_type: str = "button"
) -> ControlUnderPoint:
    return ControlUnderPoint(name=name, control_type=control_type, left=left, top=top, right=right, bottom=bottom)


def test_label_matches_on_its_distinctive_word():
    assert label_matches_control("start button", make_control("Start"))
    assert label_matches_control("clock", make_control("Clock 02:20\n22-10-2026"))
    assert label_matches_control("source control", make_control("Source Control (Ctrl+Shift+G)", control_type="tab item"))


def test_label_matches_singular_against_plural():
    assert label_matches_control("setting", make_control("Settings"))
    assert label_matches_control("downloads", make_control("Download"))


def test_kind_word_must_fit_the_name_or_the_control_type():
    # "tab" must agree: a "New chat" button is not the "new tab" Claude meant.
    assert not label_matches_control("new tab", make_control("New chat"))
    assert label_matches_control("new tab", make_control("New tab"))
    assert label_matches_control("new tab", make_control("New", control_type="tab item"))
    assert label_matches_control("search bar", make_control("Address and search bar", control_type="edit"))
    assert label_matches_control("search bar", make_control("Search", control_type="edit"))


def test_more_than_half_of_the_distinctive_words_must_match():
    assert not label_matches_control("new chat", make_control("New tab", control_type="tab item"))
    assert label_matches_control("hide sidebar", make_control("Hide sidebar"))


def test_unrelated_names_do_not_match():
    assert not label_matches_control("save button", make_control("Close"))
    assert not label_matches_control("clock", make_control("Claude - 1 running window"))
    assert not label_matches_control("start button", make_control(""))
    assert not label_matches_control(None, make_control("Start"))


def test_named_control_skips_panes_that_are_too_big():
    controls = [
        make_control("", 0, 1008, 1920, 1080, control_type="pane"),
        make_control("Taskbar", 0, 1008, 1920, 1080, control_type="pane"),
    ]
    assert find_control_named_like_label(controls, "taskbar", SCREEN_WIDTH, SCREEN_HEIGHT) is None


def test_named_control_found_among_parents():
    clock_button = make_control("Clock 02:20", 1791, 1008, 1896, 1080)
    controls = [
        make_control("", 1800, 1020, 1880, 1060, control_type="text"),
        clock_button,
        make_control("Taskbar", 0, 1008, 1920, 1080, control_type="pane"),
    ]
    assert find_control_named_like_label(controls, "clock", SCREEN_WIDTH, SCREEN_HEIGHT) == clock_button


def test_small_control_must_contain_the_point_and_be_icon_sized():
    icon = make_control("", 100, 100, 160, 160)
    wide_text = make_control("", 0, 100, 900, 160, control_type="text")
    assert find_small_control_containing_point([icon], 130, 130, 1.5, element_label=None) == icon
    assert find_small_control_containing_point([icon], 300, 130, 1.5, element_label=None) is None
    assert find_small_control_containing_point([wide_text], 130, 130, 1.5, element_label=None) is None


def test_small_control_named_as_something_else_is_never_centred_on():
    # Claude said "vs code" but its point landed on the Claude taskbar button.
    claude_button = make_control("Claude - 1 running window", 1261, 1008, 1327, 1080)
    assert find_small_control_containing_point([claude_button], 1300, 1044, 1.5, element_label="vs code") is None
    unnamed_icon = make_control("", 1261, 1008, 1327, 1080)
    assert find_small_control_containing_point([unnamed_icon], 1300, 1044, 1.5, element_label="vs code") == unnamed_icon


def test_abbreviations_match_the_initials_of_the_name():
    assert label_matches_control("vs code", make_control("Visual Studio Code - 1 running window"))
    assert label_matches_control("vscode icon", make_control("Visual Studio Code"))
    assert not label_matches_control("vs code", make_control("Claude - 1 running window"))


# The real taskbar from the bug report, in physical pixels at 150% scaling.
TASKBAR_BUTTONS = [
    make_control("Brave - 1 running window pinned", 1195, 1008, 1261, 1080),
    make_control("Claude - 1 running window", 1261, 1008, 1327, 1080),
    make_control("Visual Studio Code - 1 running window", 1327, 1008, 1393, 1080),
]


def test_nearby_search_corrects_a_guess_on_the_neighbouring_icon():
    # Claude guessed (878, 696) logical = (1317, 1044) physical, on the Claude button.
    nearest = find_nearest_control_named_like_label(
        TASKBAR_BUTTONS, "vs code", 1317, 1044, 300 * 1.5, SCREEN_WIDTH, SCREEN_HEIGHT
    )
    assert nearest is not None and nearest.name.startswith("Visual Studio Code")


def test_nearby_search_ignores_matches_too_far_from_the_guess():
    assert find_nearest_control_named_like_label(
        TASKBAR_BUTTONS, "vs code", 100, 100, 300 * 1.5, SCREEN_WIDTH, SCREEN_HEIGHT
    ) is None


def test_crop_is_centred_on_the_point():
    assert compute_crop_rectangle(960, 540, 630, 420, SCREEN_WIDTH, SCREEN_HEIGHT) == (645, 330, 630, 420)


def test_crop_slides_back_inside_the_image_near_edges():
    # Bottom-right corner (the clock): same size, moved inside instead of cut off.
    assert compute_crop_rectangle(1890, 1060, 630, 420, SCREEN_WIDTH, SCREEN_HEIGHT) == (1290, 660, 630, 420)
    assert compute_crop_rectangle(5, 5, 630, 420, SCREEN_WIDTH, SCREEN_HEIGHT) == (0, 0, 630, 420)


def test_crop_never_exceeds_a_small_image():
    assert compute_crop_rectangle(100, 100, 630, 420, 400, 300) == (0, 0, 400, 300)
