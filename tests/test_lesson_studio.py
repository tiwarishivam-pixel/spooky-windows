"""Offline checks for the drawing protocol, visible-surface selection and visual replay."""

import json
import time

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from spooky.ai.drawing_script_parser import parse_drawing_script
from spooky.ai.lesson_model import PRESETS, LessonModel, Solid
from spooky.ai.teaching_intent import TeachingIntent, analyze_request
from spooky.ui.drawing_planner import PlannedDrawing
from spooky.ui.lesson_studio import LessonStudio
from spooky.ui.solid_render import render


@pytest.mark.parametrize("question", [
    "Show me a jet engine", "Show an electric motor in 3D", "Teach me about a water molecule",
    "Show me a three dimensional building", "Heart ka 3D model dikhao", "Explain a cutaway of a turbine",
])
def test_spatial_teaching(question):
    request = analyze_request(question)
    assert request.intent == TeachingIntent.LESSON and request.wants_model
    assert request.public_topic is None


def test_distinguish_3d_tool_from_3d_lesson():
    for question in ("Where is the 3D menu in Blender?", "How do I export a 3D model in Draft Lab?"):
        assert analyze_request(question).intent == TeachingIntent.GUIDANCE
    assert analyze_request("Explain a turbine on the whiteboard").interactive_board
    assert analyze_request("Teach me chemistry without 3D").avoid_model
    assert analyze_request("Just tell me how the 3D engine works").intent == TeachingIntent.ANSWER_ONLY


def test_model_tag_is_data_only():
    part = {"name": "Wall", "kind": "box", "at": [1, 2, 3], "size": [.1, 2, 3],
            "note": "Carries load", "color": "steel"}
    def parse(parts):
        payload = json.dumps({"shape": "model", "title": "Tower", "parts": parts})
        script = parse_drawing_script(f"See <draw>{payload}</draw> this.")
        assert script.spoken_text == "See this."
        return script.drawing_commands

    assert parse([part])[0].model.parts[0].center == (1, 2, 3)
    for bad in ({"at": [0, float("nan"), 0]}, {"at": [3, True, 1]}, {"size": [1, -1, 2]},
                {"kind": "script"}, {"rotate": [0, 0, 361]}, {"name": "<write>bad</write>"}, {"color": []}):
        assert not parse([dict(part, **bad)])
    assert not parse([part] * 25)
    assert not parse_drawing_script('<draw>{"shape":"model","preset":"missing"}</draw>').drawing_commands


@pytest.mark.parametrize("preset", list(PRESETS))
def test_projected_mesh_rotates_and_picks_visible_parts(preset):
    model = PRESETS[preset]()
    frame = render(model, 300, 240, 25, 20, 1.)
    turned = render(model, 300, 240, 130, 10, 1.)
    assert np.count_nonzero(frame.rgba[:, :, 3]) > 200
    assert not np.array_equal(frame.rgba, turned.rgba)
    assert len(np.unique(frame.part_ids)) >= 4
    assert frame.pick(-.1, .3) == -1
    assert np.array_equal(frame.rgba[:, :, 3] == 255, frame.part_ids >= 0)


@pytest.mark.parametrize("kind", ["sphere", "box", "cylinder"])
def test_picking_uses_depth_even_for_axis_aligned_parts(kind):
    model = LessonModel("Example", (
        Solid("Front", "Closer", kind, (0, 0, .7), (1, 1, 1), "teal"),
        Solid("Back", "Further", kind, (0, 0, -.7), (1, 1, 1), "blue"),
    ))
    assert render(model, 150, 150, 0, 0, 1.).pick(.5, .5) == 0
    assert render(model, 150, 150, 180, 0, 1.).pick(.5, .5) == 1
    hidden = render(model, 150, 150, 0, 0, 1., "Back")
    assert hidden.anchor is None
    isolated = render(model, 150, 150, 0, 0, 1., "Back", True)
    assert isolated.pick(*isolated.anchor) == 1
    assert np.any(render(model, 150, 150, 0, 90, 1.).part_ids >= 0)


def test_studio_plays_selects_and_forgets():
    app = QApplication.instance() or QApplication([])
    studio = LessonStudio()
    captured = []
    studio.ask_about.connect(captured.append)
    screen = QRect(0, 0, 1280, 720)
    model = PRESETS["water"]()
    owner = object()
    try:
        assert studio.record(owner, [
            PlannedDrawing("model", screen, 10, .1, model=model),
            PlannedDrawing("focus", screen, 12, .1, text="Oxygen"),
            PlannedDrawing("work", screen, 14, .5, text="H2O", ink="teal"),
        ])
        assert studio.view.model is model and studio.view.selected == "Oxygen"
        assert studio.page.marks[0].text == "H2O"
        studio.ask.click()
        assert "Oxygen" in captured[0] and "Water molecule" in captured[0]
        studio.step(-1)
        assert studio.now == 12.1 and not studio.page.marks
        studio.replay()
        assert studio.clock.isActive()
        studio.toggle()
        assert not studio.clock.isActive()
        studio.progress.setValue(1000)
        assert studio.now == studio.end
        studio.pen.click()
        QTest.mousePress(studio.page, Qt.MouseButton.LeftButton, pos=QPoint(14, 14))
        QTest.mouseMove(studio.page, QPoint(44, 40))
        QTest.mouseRelease(studio.page, Qt.MouseButton.LeftButton, pos=QPoint(44, 40))
        assert len(studio.page.strokes) == 1
        assert not studio.page.grab().isNull()
        studio.page.undo()
        assert not studio.page.strokes
        deadline = time.monotonic() + 6
        while (studio.view.busy or studio.view.frame is None) and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        assert studio.view.frame is not None and not studio.view.grab().isNull()
        positions = np.argwhere(studio.view.frame.part_ids == 2)
        vertical, horizontal = positions[len(positions) // 2]
        height, width = studio.view.frame.part_ids.shape
        point = QPoint(round((horizontal + .5) * studio.view.width() / width),
                       round((vertical + .5) * studio.view.height() / height))
        QTest.mouseClick(studio.view, Qt.MouseButton.LeftButton, pos=point)
        assert studio.view.selected == "Left hydrogen"
        studio.isolate.click()
        assert studio.view.isolate
        studio.spread.click()
        assert studio.view.spread > 1
        QTest.keyClick(studio.view, Qt.Key.Key_Right)
        assert studio.view.yaw == 37
        studio.view.zoom_by(1.2)
        assert studio.view.zoom == 1.2
        studio.close()
        assert not studio.isVisible() and not studio.view.busy and not studio.view.poll.isActive()
        studio.record(owner, [PlannedDrawing("work", screen, 15, .5, text="Check")])
        assert not studio.isVisible()
    finally:
        studio.forget()
        assert not studio.entries and not studio.page.marks and studio.view.model is None
        assert studio.view.renderer is None
        studio.deleteLater()
        app.sendPostedEvents(studio, QEvent.Type.DeferredDelete)
