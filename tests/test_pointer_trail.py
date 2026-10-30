import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402

from spooky.ai.claude_vision_client import ConversationExchange, LabeledImage, drop_stale_earlier_screens  # noqa: E402
from spooky.ai.model_router import AUTO_MODEL_CHOICE, DEEP_MODEL, route_question  # noqa: E402
from spooky.ui.pointer_trail import (  # noqa: E402
    PointerTrailPath,
    bounding_box,
    paint_trail_on_screenshot,
    trail_points_in_screenshot_pixels,
)


def test_a_resting_hand_is_not_a_trail():
    trail_path = PointerTrailPath()
    for x, y in [(100, 100), (101, 100), (103, 101), (105, 102), (108, 102), (104, 103)]:
        trail_path.add_point(x, y)
    assert not trail_path.is_meaningful


def test_tiny_steps_are_skipped():
    trail_path = PointerTrailPath()
    assert trail_path.add_point(100, 100) is True
    assert trail_path.add_point(100.5, 100) is False
    assert trail_path.points == [(100, 100)]


def test_a_real_movement_is_a_trail():
    trail_path = PointerTrailPath()
    for x in range(100, 160, 5):
        trail_path.add_point(x, 200)
    assert trail_path.is_meaningful


def test_trail_points_map_to_screenshot_pixels_on_the_right_screen():
    second_screen = QRect(1920, 0, 1920, 1080)
    points = [(100.0, 100.0), (2400.0, 540.0)]
    assert trail_points_in_screenshot_pixels(points, second_screen, 1280, 720) == [(320.0, 360.0)]


def test_bounding_box_covers_the_points():
    assert bounding_box([(10.5, 40.0), (30.0, 20.2), (20.0, 60.9)]) == (10, 20, 30, 60)


def test_trail_is_painted_into_the_screenshot():
    white = QColor("#FFFFFF")
    image = QImage(200, 200, QImage.Format.Format_RGB32)
    image.fill(white)
    paint_trail_on_screenshot(image, [(20.0, 100.0), (100.0, 100.0), (180.0, 100.0)], QColor("#2F7BFF"))
    assert image.pixelColor(100, 100) != white
    assert image.pixelColor(100, 20) == white


def test_a_drawn_trail_always_goes_to_the_deep_model():
    model_route = route_question("who wrote hamlet", AUTO_MODEL_CHOICE, "low", user_drew_on_screen=True)
    assert model_route.model == DEEP_MODEL
    assert model_route.reason == "drew on the screen while asking"


def test_earlier_screen_stops_riding_along_after_a_long_gap():
    earlier_screen = LabeledImage(image_bytes=b"\xff\xd8", label="screen 1")
    history = [ConversationExchange("what is this", "a chart", screenshot_images=(earlier_screen,))]
    assert drop_stale_earlier_screens(history, None)[0].screenshot_images == (earlier_screen,)
    assert drop_stale_earlier_screens(history, 60.0)[0].screenshot_images == (earlier_screen,)
    assert drop_stale_earlier_screens(history, 3600.0)[0].screenshot_images == ()
    # The words are still there for context, and the original is untouched.
    assert drop_stale_earlier_screens(history, 3600.0)[0].user_transcript == "what is this"
    assert history[0].screenshot_images == (earlier_screen,)
