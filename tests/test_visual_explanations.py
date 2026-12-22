import pytest
from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

import spooky.ui.drawing_board as drawing_board_module
from spooky.ai.drawing_script_parser import parse_drawing_script
from spooky.screen.screen_capture import ScreenCapture
from spooky.ui.drawing_board import FADE_OUT_SECONDS, LINGER_AFTER_SPEECH_SECONDS, DrawingBoard
from spooky.ui.drawing_planner import HIGHLIGHT_LIFETIME_SECONDS, REGION_PADDING_IN_PIXELS, plan_drawings
from spooky.ui.buddy_overlay_window import BuddyOverlayWindow, BUDDY_RESTING_ROTATION_DEGREES

SCREEN_GEOMETRY = QRect(0, 0, 1280, 720)


def test_stationary_pointer_lands_immediately_and_ignores_old_timer(fake_screen_capture):
    buddy = BuddyOverlayWindow()
    buddy.navigate_to_screen_point(QPointF(200, 100), None)
    first_identifier = buddy.bubble_sequence_identifier
    buddy.navigate_to_screen_point(QPointF(370, 90), None)
    buddy._finish_pointing(first_identifier)
    buddy.move_target(0, 15)
    assert buddy.is_busy_navigating
    assert buddy.buddy_position + buddy._triangle_tip_offset(BUDDY_RESTING_ROTATION_DEGREES) == QPointF(370, 105)
    buddy.cancel_navigation()
    assert not buddy.is_busy_navigating


def test_whiteboard_is_timed_and_click_through(fake_screen_capture, monkeypatch):
    clock = FakeClock(100.0)
    monkeypatch.setattr(drawing_board_module, "time", clock)
    script = parse_drawing_script(
        '<draw>{"shape":"work","text":"2x = 8","side":"left"}</draw> Divide by two. '
        '<draw>{"shape":"work","text":"x = 4"}</draw> Check it.'
    )
    assert script.spoken_text == "Divide by two. Check it."
    lines = plan_drawings(script.drawing_commands, lambda screen: fake_screen_capture, 100, lambda offset: offset / 10)
    assert lines[1].start_time == 101.5
    board = DrawingBoard()
    board.planned_drawings = lines
    assert board.drawings_visible_on(SCREEN_GEOMETRY, 101.0) == lines[:1]
    clock.current_time = 102
    canvas = board._canvas_for(SCREEN_GEOMETRY)
    assert canvas.windowFlags() & Qt.WindowType.WindowTransparentForInput
    rendered = canvas.grab().toImage()
    # A native window grab is in physical pixels, while the board uses Qt
    # logical coordinates. This laptop and the headless runner differ here.
    pixel_ratio = rendered.devicePixelRatio()
    assert rendered.pixelColor(round(40 * pixel_ratio), round(76 * pixel_ratio)).alpha() > 0
    assert rendered.pixelColor(round(1100 * pixel_ratio), round(76 * pixel_ratio)).alpha() == 0
    board._advance_frame()
    clock.current_time += 5
    board._advance_frame()
    assert board.board_opacity == 1.0
    board.clear_now()
    assert not board.has_drawings


def test_whiteboard_rejects_truncated_or_empty_equations():
    assert not parse_drawing_script('<draw>{"shape":"work","text":"  "}</draw>').drawing_commands
    oversized = "1+" * 50 + "2"
    assert not parse_drawing_script('<draw>{"shape":"work","text":"' + oversized + '"}</draw>').drawing_commands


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


def test_writing_and_sketch_animate_without_moving_on_scroll(fake_screen_capture):
    from PySide6.QtGui import QPainter
    from spooky.ui.lesson_board import LessonBoard
    first, sketch, words = plan(
        '<draw>{"shape":"work","text":"2x + 3 = 11"}</draw> Start. '
        '<draw>{"shape":"sketch","items":[{"shape":"ellipse","box":[10,20,130,140]},'
        '{"shape":"arrow","points":[[140,80],[330,80]]},{"shape":"label","at":[400,80],"text":"Result"}]}</draw>'
        ' Here. <draw>{"shape":"work","text":"Subtract three on each side"}</draw> Finish.',
        fake_screen_capture,
    )
    assert 0 < first.duration < 2 and first.end_time < sketch.start_time
    assert sketch.duration > 0 and sketch.end_time < words.start_time
    board = DrawingBoard()
    board.planned_drawings = [first, sketch, words]
    lesson = LessonBoard()

    def render(now):
        image = QImage(1280, 720, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        try:
            lesson.paint(painter, SCREEN_GEOMETRY, board.drawings_visible_on(SCREEN_GEOMETRY, now), now)
        finally:
            painter.end()
        return image

    assert render(first.start_time + 0.1) != render(first.end_time)
    assert render(sketch.start_time + 0.15) != render(sketch.end_time)
    assert render(words.start_time + 0.2) != render(words.end_time)
    final = render(words.end_time)
    board.move_drawings(45, -80)
    assert render(words.end_time) == final
    board.clear_now()


@pytest.mark.parametrize("items", [
    '[]', '[{"shape":"reference","url":"https://example.org"}]',
    '[{"shape":"sketch","items":[]}]', '[{"shape":"ellipse","box":[0,0,900,600]}]',
    '[{"shape":"line","points":[[0,1],[NaN,2]]}]',
])
def test_invalid_sketch_is_not_spoken_or_painted(items):
    result = parse_drawing_script('<draw>{"shape":"sketch","items":' + items + '}</draw> Explain.')
    assert result.spoken_text == "Explain."
    assert not result.drawing_commands


@pytest.mark.parametrize("image_host", ["upload.wikimedia.org", "thumb.wikimedia.org"])
def test_offline_reference_search_uses_only_commons_rasters(fake_screen_capture, monkeypatch, image_host):
    import threading
    import httpx
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QPainter
    from spooky.ai.diagram_reference import fetch_diagram
    from spooky.ui.drawing_planner import DrawingPlanSession
    from spooky.ui.lesson_board import LessonBoard

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert fake_screen_capture.full_resolution_image.save(buffer, "PNG")
    requests = []

    def respond(request):
        requests.append(request.url.host)
        assert 5 < request.extensions["timeout"]["read"] <= 8
        if request.url.host == "commons.wikimedia.org":
            assert request.url.params["gsrsearch"] == "water cycle diagram"
            def page(host, license_name):
                return {"title": "File:water.png", "imageinfo": [{
                    "thumburl": "https://" + host + "/wikipedia/commons/thumb/water.png",
                    "extmetadata": {"LicenseShortName": {"value": license_name}},
                }]}
            return httpx.Response(200, json={"query": {"pages": [
                page("example.com", "CC0"), page("upload.wikimedia.org", "All rights reserved"),
                page("thumb.wikimedia.org.example.com", "Public domain"),
                page("thumb.wikimedia.org", "CC BY-SA 4.0"),
                page(image_host, "CC0"), page(image_host, "Public domain"),
            ]}})
        if len(requests) == 2:
            raise httpx.ReadTimeout("First thumbnail unavailable")
        return httpx.Response(200, content=bytes(buffer.data()))

    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **options: real_client(transport=httpx.MockTransport(respond), **options))
    cancelled = threading.Event()
    reference = fetch_diagram("water cycle", cancelled)
    assert reference and not QImage.fromData(reference.jpeg).isNull()
    assert requests == ["commons.wikimedia.org", image_host, image_host]
    commands = parse_drawing_script('<draw>{"shape":"reference"}</draw> Here.').drawing_commands
    assert not plan_drawings(commands, lambda screen: fake_screen_capture, 0, lambda offset: 0)
    drawings = DrawingPlanSession(lambda screen: fake_screen_capture, reference).plan_piece(commands, 0, lambda offset: 0)
    surface = fake_screen_capture.full_resolution_image.copy()
    painter = QPainter(surface)
    try:
        LessonBoard().paint(painter, SCREEN_GEOMETRY, drawings, 1)
    finally:
        painter.end()
    cancelled.set()
    assert fetch_diagram("water cycle", cancelled) is None
    assert len(requests) == 3
