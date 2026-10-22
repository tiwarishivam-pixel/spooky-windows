import math

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from spooky.ai.drawing_script_parser import parse_drawing_script
from spooky.screen.screen_capture import ScreenCapture
from spooky.ui.drawing_planner import plan_drawings


@pytest.fixture(scope="module")
def fake_screen_capture():
    QApplication.instance() or QApplication([])
    blank_screen = QImage(1280, 720, QImage.Format.Format_RGB32)
    blank_screen.fill(QColor("#F0F0F0"))
    return ScreenCapture(
        jpeg_image_bytes=b"",
        label="",
        is_cursor_screen=True,
        screen_geometry=QRect(0, 0, 1280, 720),
        screenshot_width_in_pixels=1280,
        screenshot_height_in_pixels=720,
        full_resolution_image=blank_screen,
        device_pixel_ratio=1.0,
        available_geometry=QRect(0, 0, 1280, 672),
    )


def plan(reply_text: str, screen_capture: ScreenCapture):
    parse_result = parse_drawing_script(reply_text)
    return parse_result, plan_drawings(parse_result.drawing_commands, lambda screen_number: screen_capture, 100.0, lambda offset: 0.0)


def test_every_new_shape_parses():
    parse_result = parse_drawing_script(
        '<draw>[{"shape":"board","title":"t","near":[1,2,30,40],"size":"large"},'
        '{"shape":"math","on":"board","at":[10,10],"latex":"\\\\frac{a}{b}"},'
        '{"shape":"plot","on":"board","box":[0,0,500,500],"x":[-2,2],"y":[0,4],"functions":[{"f":"x^2"}],"points":[{"x":1,"y":1}]},'
        '{"shape":"callout","target":[5,5],"at":[50,50],"text":"here"},'
        '{"shape":"step","at":[9,9],"number":3},'
        '{"shape":"spotlight","box":[0,0,100,100]},'
        '{"shape":"zoom","box":[0,0,20,20],"at":[200,200],"scale":9},'
        '{"shape":"link","from":[1,1],"to":[300,300]}]</draw> hi'
    )
    shapes = {command.shape: command for command in parse_result.drawing_commands}
    assert set(shapes) == {"board", "math", "plot", "callout", "step", "spotlight", "zoom", "link"}
    assert shapes["math"].latex == "\\frac{a}{b}" and shapes["math"].is_on_board
    assert shapes["plot"].plot_functions[0].expression == "x^2" and shapes["plot"].y_range == (0.0, 4.0)
    assert shapes["step"].step_number == 3
    assert shapes["zoom"].zoom_scale == 4.0  # clamped
    assert shapes["board"].board_size == "large" and shapes["board"].near_box == (1.0, 2.0, 30.0, 40.0)


def test_unsafe_graph_formulas_are_dropped():
    parse_result = parse_drawing_script(
        '<draw>{"shape":"plot","box":[0,0,9,9],"functions":[{"f":"__import__(\'os\')"},{"f":"2*x"}]}</draw>'
    )
    assert [function.expression for function in parse_result.drawing_commands[0].plot_functions] == ["2*x"]


def test_board_appears_first_and_never_covers_the_subject(fake_screen_capture):
    _, planned = plan(
        '<draw>{"shape":"spotlight","box":[40,500,400,560]}</draw> look '
        '<draw>{"shape":"math","on":"board","at":[20,60],"latex":"x^{2}"}</draw> done',
        fake_screen_capture,
    )
    kinds = [planned_drawing.kind for planned_drawing in planned]
    assert kinds == ["spotlight", "board", "image"]
    board_left, board_top, board_right, board_bottom = planned[1].box
    assert board_right <= 40 or board_left >= 400 or board_bottom <= 500 or board_top >= 560
    # Board drawings stay put when the page scrolls; page marks don't.
    assert planned[1].is_fixed_to_screen and planned[2].is_fixed_to_screen and not planned[0].is_fixed_to_screen


def test_graph_draws_axes_curve_and_labelled_points(fake_screen_capture):
    _, planned = plan(
        '<draw>{"shape":"plot","on":"board","box":[480,30,980,600],"x":[-1,5],"y":[-2,6],'
        '"functions":[{"f":"x^2 - 4*x + 3","color":"yellow","label":"parabola"}],'
        '"points":[{"x":2,"y":-1,"label":"vertex"}]}</draw> ok',
        fake_screen_capture,
    )
    kinds = [planned_drawing.kind for planned_drawing in planned]
    assert kinds[0] == "board" and kinds[1] == "strokes"  # axes
    curve = next(drawing for drawing in planned if drawing.kind == "strokes" and drawing.color_name == "yellow")
    assert len(curve.strokes) == 1 and len(curve.strokes[0]) > 50
    assert any(drawing.kind == "badge" for drawing in planned)
    assert {"parabola", "vertex"} <= {drawing.text for drawing in planned if drawing.kind == "text"}


def test_link_leaves_through_the_board_edge(fake_screen_capture):
    _, planned = plan(
        '<draw>{"shape":"board","near":[40,500,400,560]}</draw> '
        '<draw>{"shape":"link","from":[500,300],"to":[200,530]}</draw> ok',
        fake_screen_capture,
    )
    board_left, board_top, board_right, board_bottom = planned[0].box
    link_start_x, link_start_y = planned[1].strokes[0][0]
    distance_to_edge = min(
        abs(link_start_x - board_left), abs(link_start_x - board_right), abs(link_start_y - board_top), abs(link_start_y - board_bottom)
    )
    assert distance_to_edge < 4.0


def test_callout_leader_stops_short_of_its_target(fake_screen_capture):
    _, planned = plan('<draw>{"shape":"callout","target":[600,300],"at":[800,200],"text":"look"}</draw> ok', fake_screen_capture)
    leader = planned[0].strokes[-1]
    closest_approach = min(math.hypot(point_x - 600, point_y - 300) for point_x, point_y in leader)
    assert closest_approach > 10
    assert planned[1].kind == "text" and planned[1].text == "look"
