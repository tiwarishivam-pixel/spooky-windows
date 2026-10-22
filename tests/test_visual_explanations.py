import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

import spooky.ui.drawing_board as drawing_board_module
from spooky.ai.drawing_script_parser import parse_drawing_script
from spooky.screen.screen_capture import ScreenCapture
from spooky.ui.drawing_board import FADE_OUT_SECONDS, LINGER_AFTER_SPEECH_SECONDS, DrawingBoard
from spooky.ui.drawing_planner import HIGHLIGHT_LIFETIME_SECONDS, REGION_PADDING_IN_PIXELS, plan_drawings

SCREEN_GEOMETRY = QRect(0, 0, 1280, 720)


@pytest.fixture(scope="module")
def fake_screen_capture():
    QApplication.instance() or QApplication([])
    blank_screen = QImage(1280, 720, QImage.Format.Format_RGB32)
    blank_screen.fill(QColor("#F0F0F0"))
    return ScreenCapture(
        jpeg_image_bytes=b"",
        label="",
        is_cursor_screen=True,
        screen_geometry=SCREEN_GEOMETRY,
        screenshot_width_in_pixels=1280,
        screenshot_height_in_pixels=720,
        full_resolution_image=blank_screen,
        device_pixel_ratio=1.0,
    )


def plan(reply_text: str, screen_capture: ScreenCapture, speech_start_time: float = 100.0):
    parse_result = parse_drawing_script(reply_text)
    return plan_drawings(
        parse_result.drawing_commands, lambda screen_number: screen_capture, speech_start_time, lambda offset: 0.0
    )


class FakeClock:
    def __init__(self, current_time: float) -> None:
        self.current_time = current_time

    def monotonic(self) -> float:
        return self.current_time


def test_label_is_a_pill_centred_on_its_anchor(fake_screen_capture):
    (label,) = plan('<draw>{"shape":"label","at":[640,200],"text":"price"}</draw> ok', fake_screen_capture)
    assert label.kind == "label" and label.text == "price" and label.text_anchor == (640.0, 200.0)


def test_region_frames_its_content_with_a_closed_dashed_outline(fake_screen_capture):
    (region,) = plan('<draw>{"shape":"region","box":[100,100,300,200]}</draw> ok', fake_screen_capture)
    padding = REGION_PADDING_IN_PIXELS
    assert region.kind == "region" and region.box == (100 - padding, 100 - padding, 300 + padding, 200 + padding)
    (outline,) = region.strokes
    assert outline[0] == pytest.approx(outline[-1])
    left, top, right, bottom = region.box
    assert all(left - 0.01 <= x <= right + 0.01 and top - 0.01 <= y <= bottom + 0.01 for x, y in outline)


def test_marks_are_drawn_one_after_another(fake_screen_capture):
    first, second = plan(
        '<draw>[{"shape":"ellipse","box":[100,100,200,150]},{"shape":"arrow","points":[[400,400],[220,160]]}]</draw> ok',
        fake_screen_capture,
    )
    assert first.kind == second.kind == "strokes"
    assert second.start_time >= first.end_time
    # The arrow has its shaft and two barbs.
    assert len(second.strokes) == 3


def test_highlight_fades_by_itself_after_two_seconds(fake_screen_capture):
    (highlight,) = plan('<draw>{"shape":"highlight","box":[100,100,300,120]}</draw> ok', fake_screen_capture)
    assert highlight.lifetime_seconds == HIGHLIGHT_LIFETIME_SECONDS
    drawing_board = DrawingBoard()
    drawing_board.planned_drawings = [highlight]
    assert drawing_board.drawings_visible_on(SCREEN_GEOMETRY, highlight.end_time + 1.0) == [highlight]
    assert drawing_board.drawings_visible_on(SCREEN_GEOMETRY, highlight.end_time + HIGHLIGHT_LIFETIME_SECONDS + 1.0) == []


def test_clear_wipes_the_marks_before_it(fake_screen_capture):
    ring, clear, label = plan(
        '<draw>{"shape":"ellipse","box":[100,100,200,150]}</draw> first. <draw>{"shape":"clear"}</draw>'
        ' <draw>{"shape":"label","at":[50,50],"text":"next"}</draw> second.',
        fake_screen_capture,
    )
    drawing_board = DrawingBoard()
    drawing_board.planned_drawings = [ring, clear, label]
    later = max(ring.end_time, label.end_time) + 0.5
    assert drawing_board.drawings_visible_on(SCREEN_GEOMETRY, later) == [label]


def test_marks_stay_while_spooky_talks_and_clear_once_it_stops(fake_screen_capture, monkeypatch):
    (ring,) = plan('<draw>{"shape":"ellipse","box":[100,100,200,150]}</draw> ok', fake_screen_capture)
    fake_clock = FakeClock(ring.end_time + 5.0)
    monkeypatch.setattr(drawing_board_module, "time", fake_clock)
    speech_state = {"is_playing": True}
    drawing_board = DrawingBoard(is_speech_playing=lambda: speech_state["is_playing"])
    drawing_board.planned_drawings = [ring]

    # Long after the ring was drawn, it is still there because Spooky is still talking.
    drawing_board._advance_frame()
    assert drawing_board.has_drawings and drawing_board.board_opacity == 1.0

    # Speech ends: the marks hold briefly, fade, then are gone.
    speech_state["is_playing"] = False
    drawing_board._advance_frame()
    fake_clock.current_time += LINGER_AFTER_SPEECH_SECONDS + 0.01
    drawing_board._advance_frame()
    assert drawing_board.has_drawings and drawing_board.fade_out_start_time is not None
    fake_clock.current_time += FADE_OUT_SECONDS / 2
    assert 0.0 < drawing_board.board_opacity < 1.0
    fake_clock.current_time += FADE_OUT_SECONDS
    drawing_board._advance_frame()
    assert not drawing_board.has_drawings


def test_pen_follows_the_mark_being_drawn(fake_screen_capture):
    (arrow,) = plan('<draw>{"shape":"arrow","points":[[100,100],[500,100]]}</draw> ok', fake_screen_capture)
    drawing_board = DrawingBoard()
    drawing_board.planned_drawings = [arrow]
    pen_at_start = drawing_board.pen_position(arrow.start_time)
    pen_halfway = drawing_board.pen_position(arrow.start_time + arrow.duration * 0.3)
    assert pen_at_start.x() < pen_halfway.x()
    assert drawing_board.pen_position(arrow.end_time + 10) is None
