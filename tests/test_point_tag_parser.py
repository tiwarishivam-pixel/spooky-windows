from clicky.ai.point_tag_parser import map_screenshot_point_to_screen_point, parse_pointing_tag


def test_tag_with_coordinate_and_label_is_parsed_and_stripped():
    parse_result = parse_pointing_tag(
        "click the color inspector up top. [POINT:1100,42:color inspector]"
    )
    assert parse_result.spoken_text == "click the color inspector up top."
    assert parse_result.coordinate_in_screenshot_pixels == (1100.0, 42.0)
    assert parse_result.element_label == "color inspector"
    assert parse_result.screen_number is None


def test_tag_with_screen_number_is_parsed():
    parse_result = parse_pointing_tag("see the terminal? [POINT:400,300:terminal:screen2]")
    assert parse_result.coordinate_in_screenshot_pixels == (400.0, 300.0)
    assert parse_result.element_label == "terminal"
    assert parse_result.screen_number == 2


def test_point_none_has_no_coordinate():
    parse_result = parse_pointing_tag("html is the skeleton of a web page. [POINT:none]")
    assert parse_result.spoken_text == "html is the skeleton of a web page."
    assert parse_result.coordinate_in_screenshot_pixels is None
    assert parse_result.element_label == "none"


def test_reply_without_tag_is_spoken_unchanged():
    parse_result = parse_pointing_tag("just a plain answer")
    assert parse_result.spoken_text == "just a plain answer"
    assert parse_result.coordinate_in_screenshot_pixels is None
    assert parse_result.element_label is None


def test_tag_in_the_middle_of_the_reply_is_ignored():
    parse_result = parse_pointing_tag("[POINT:1,2:x] and then more words")
    assert parse_result.coordinate_in_screenshot_pixels is None


def test_screenshot_point_scales_onto_secondary_screen():
    # A 1280x720 screenshot of a 1920x1080 screen placed to the right of the primary one.
    screen_x, screen_y = map_screenshot_point_to_screen_point(
        coordinate_in_screenshot_pixels=(640, 360),
        screenshot_width_in_pixels=1280,
        screenshot_height_in_pixels=720,
        screen_geometry_left=1920,
        screen_geometry_top=0,
        screen_geometry_width=1920,
        screen_geometry_height=1080,
    )
    assert (screen_x, screen_y) == (1920 + 960, 540)


def test_screenshot_point_outside_the_image_is_clamped():
    screen_x, screen_y = map_screenshot_point_to_screen_point(
        coordinate_in_screenshot_pixels=(5000, -20),
        screenshot_width_in_pixels=1280,
        screenshot_height_in_pixels=720,
        screen_geometry_left=0,
        screen_geometry_top=0,
        screen_geometry_width=1280,
        screen_geometry_height=720,
    )
    assert (screen_x, screen_y) == (1280, 0)
