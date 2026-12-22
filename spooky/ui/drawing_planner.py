"""
Turns Claude's drawing commands into drawings on the real screen, each with
its place and its moment to appear.

Draw on the screen beside the content being discussed. Place diagrams in
free space to avoid covering the material they explain.

Planning runs on the speech thread. It only uses plain data and QRect, no
widgets, so it is safe there. The result is a list of PlannedDrawing that the
DrawingBoard (main thread) paints.
"""

import math
import random
from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import QRect

from spooky.ai.diagram_reference import DiagramReference
from spooky.ai.drawing_script_parser import DrawingCommand
from spooky.ai.lesson_model import LessonModel
from spooky.ai.point_tag_parser import map_screenshot_point_to_screen_point
from spooky.screen.screen_capture import ScreenCapture
from spooky.ui.hand_drawn_strokes import (
    Point,
    Stroke,
    arrowhead_strokes,
    hand_drawn_loop,
    hand_drawn_path,
    rounded_box_outline,
    stroke_length,
)

# How fast the pen moves, and limits so short marks are still visible being
# drawn and long routes don't hold up the next drawing for ages.
PEN_SPEED_IN_PIXELS_PER_SECOND = 1000.0
SHORTEST_STROKE_SECONDS = 0.3
LONGEST_STROKE_SECONDS = 1.4
HIGHLIGHT_SWIPE_SECONDS = 0.35
LABEL_POP_SECONDS = 0.25
# A highlight is a quick "look here": it fades on its own this long after it's drawn.
HIGHLIGHT_LIFETIME_SECONDS = 2.0
# A short pause between drawings, like a pen lifting off the screen.
PAUSE_BETWEEN_DRAWINGS_SECONDS = 0.08
# Boxes and dashed regions sit a little outside what they mark, so they frame it without touching it.
BOX_PADDING_IN_PIXELS = 4.0
BOX_CORNER_RADIUS_IN_PIXELS = 6.0
REGION_PADDING_IN_PIXELS = 5.0
REGION_CORNER_RADIUS_IN_PIXELS = 8.0


@dataclass
class PlannedDrawing:
    """One drawing, mapped onto the real screen and given its moment to appear."""

    # "strokes", "region", "highlight", "label", "work" or "clear".
    kind: str
    # Qt logical geometry of the monitor it is drawn on.
    screen_geometry: QRect
    start_time: float
    duration: float
    # Global logical coordinates from here on.
    strokes: list[Stroke] = field(default_factory=list)
    # region / highlight: left, top, right, bottom.
    box: tuple[float, float, float, float] | None = None
    # label: the words and the centre of the pill.
    text: str = ""
    text_anchor: Point | None = None
    # Seconds after it finishes drawing that it fades away by itself (None: stays while Spooky talks).
    lifetime_seconds: float | None = None
    board_side: str = "right"
    parts: tuple[DrawingCommand, ...] = ()
    reference: DiagramReference | None = None
    model: LessonModel | None = None
    ink: str = "blue"

    @property
    def end_time(self) -> float:
        return self.start_time + self.duration

    def progress_at(self, current_time: float) -> float:
        if self.duration <= 0:
            return 1.0
        return max(0.0, min(1.0, (current_time - self.start_time) / self.duration))


def move_planned_drawing(planned_drawing: PlannedDrawing, moved_x: float, moved_y: float) -> None:
    """Shifts a drawing with the content it sits on (when the page scrolls or the window moves)."""
    planned_drawing.strokes = [
        [(point_x + moved_x, point_y + moved_y) for point_x, point_y in stroke] for stroke in planned_drawing.strokes
    ]
    if planned_drawing.box is not None:
        left, top, right, bottom = planned_drawing.box
        planned_drawing.box = (left + moved_x, top + moved_y, right + moved_x, bottom + moved_y)
    if planned_drawing.text_anchor is not None:
        planned_drawing.text_anchor = (planned_drawing.text_anchor[0] + moved_x, planned_drawing.text_anchor[1] + moved_y)


# MARK: - Planning


def plan_drawings(
    drawing_commands: list[DrawingCommand],
    resolve_screen_capture: Callable[[int | None], ScreenCapture],
    speech_start_time: float,
    seconds_into_speech_for_character: Callable[[int], float],
) -> list[PlannedDrawing]:
    """Plans one batch of commands in a fresh session (see DrawingPlanSession)."""
    return DrawingPlanSession(resolve_screen_capture).plan_piece(
        drawing_commands, speech_start_time, seconds_into_speech_for_character
    )


class DrawingPlanSession:
    """
    Plans one answer's drawings piece by piece, as each piece of speech starts
    (the reply is spoken while Claude is still writing it). Remembers when the
    last drawing ends, so a new piece never starts drawing over one still in
    progress: one mark at a time, like a teacher's pen.
    """

    def __init__(
        self, resolve_screen_capture: Callable[[int | None], ScreenCapture],
        reference: DiagramReference | None = None,
    ) -> None:
        self.reference = reference
        self.resolve_screen_capture = resolve_screen_capture
        self.previous_drawing_end_time = -math.inf
        self.planned_command_count = 0

    def plan_piece(
        self,
        drawing_commands: list[DrawingCommand],
        speech_start_time: float,
        seconds_into_speech_for_character: Callable[[int], float],
    ) -> list[PlannedDrawing]:
        planned_drawings: list[PlannedDrawing] = []
        for drawing_command in drawing_commands:
            words_start_time = speech_start_time + seconds_into_speech_for_character(
                drawing_command.speech_character_offset
            )
            start_time = max(words_start_time, self.previous_drawing_end_time)
            # Same command, same wobble: seeded so a redraw never shimmers.
            random_generator = random.Random(self.planned_command_count * 7919 + len(drawing_command.shape))
            self.planned_command_count += 1
            planned_drawing = self._plan_command(drawing_command, start_time, random_generator)
            if planned_drawing is None:
                continue
            planned_drawings.append(planned_drawing)
            # After a clear too, so the next mark starts strictly after the wipe and isn't wiped with the rest.
            self.previous_drawing_end_time = planned_drawing.end_time + PAUSE_BETWEEN_DRAWINGS_SECONDS
        return planned_drawings

    # MARK: Commands

    def _screen_point(self, screen_capture: ScreenCapture, screenshot_point: Point) -> Point:
        screen_geometry = screen_capture.screen_geometry
        return map_screenshot_point_to_screen_point(
            screenshot_point,
            screen_capture.screenshot_width_in_pixels,
            screen_capture.screenshot_height_in_pixels,
            screen_geometry.x(),
            screen_geometry.y(),
            screen_geometry.width(),
            screen_geometry.height(),
        )

    def _screen_box(self, screen_capture: ScreenCapture, screenshot_box) -> tuple[float, float, float, float]:
        left, top = self._screen_point(screen_capture, (screenshot_box[0], screenshot_box[1]))
        right, bottom = self._screen_point(screen_capture, (screenshot_box[2], screenshot_box[3]))
        return (left, top, right, bottom)

    def _plan_command(
        self, drawing_command: DrawingCommand, start_time: float, random_generator: random.Random
    ) -> PlannedDrawing | None:
        screen_capture = self.resolve_screen_capture(drawing_command.screen_number)
        common_fields = {"screen_geometry": QRect(screen_capture.screen_geometry), "start_time": start_time}
        shape = drawing_command.shape

        if shape == "clear":
            return PlannedDrawing(kind="clear", duration=0.0, **common_fields)

        if shape in ("model", "focus"):
            return PlannedDrawing(kind=shape, model=drawing_command.model, text=drawing_command.text,
                                  duration=.18, **common_fields)

        if shape == "work":
            return PlannedDrawing(
                kind="work", text=drawing_command.text, ink=drawing_command.ink, board_side=drawing_command.board_side,
                duration=min(2.4, 0.38 + 0.067 * len(drawing_command.text)), **common_fields
            )

        if shape == "sketch":
            return PlannedDrawing(
                kind="sketch", parts=drawing_command.parts, board_side=drawing_command.board_side,
                duration=min(4.0, 0.55 * len(drawing_command.parts)), **common_fields
            )

        if shape == "reference" and self.reference:
            return PlannedDrawing(
                kind="reference", reference=self.reference, board_side=drawing_command.board_side,
                duration=0.0, **common_fields
            )

        if shape in ("line", "curve", "arrow"):
            screen_points = [self._screen_point(screen_capture, point) for point in drawing_command.points]
            # An arrow through several points bends through them; with two it is straight.
            is_curved = shape == "curve" or (shape == "arrow" and len(screen_points) > 2)
            main_stroke = hand_drawn_path(screen_points, is_curved, random_generator)
            strokes = [main_stroke]
            if shape == "arrow" and stroke_length(main_stroke) > 4:
                strokes.extend(arrowhead_strokes(main_stroke, head_length=13.0))
            return PlannedDrawing(kind="strokes", strokes=strokes, duration=_pen_seconds(strokes), **common_fields)

        if shape == "ellipse":
            ring = hand_drawn_loop(self._screen_box(screen_capture, drawing_command.box), random_generator)
            return PlannedDrawing(kind="strokes", strokes=[ring], duration=_pen_seconds([ring]), **common_fields)

        if shape == "rect":
            left, top, right, bottom = self._screen_box(screen_capture, drawing_command.box)
            padding = BOX_PADDING_IN_PIXELS
            outline = rounded_box_outline(
                (left - padding, top - padding, right + padding, bottom + padding), BOX_CORNER_RADIUS_IN_PIXELS
            )
            return PlannedDrawing(kind="strokes", strokes=[outline], duration=_pen_seconds([outline]), **common_fields)

        if shape == "region":
            left, top, right, bottom = self._screen_box(screen_capture, drawing_command.box)
            padding = REGION_PADDING_IN_PIXELS
            framed_box = (left - padding, top - padding, right + padding, bottom + padding)
            outline = rounded_box_outline(framed_box, REGION_CORNER_RADIUS_IN_PIXELS)
            return PlannedDrawing(
                kind="region", strokes=[outline], box=framed_box, duration=_pen_seconds([outline]), **common_fields
            )

        if shape == "highlight":
            return PlannedDrawing(
                kind="highlight",
                box=self._screen_box(screen_capture, drawing_command.box),
                duration=HIGHLIGHT_SWIPE_SECONDS,
                lifetime_seconds=HIGHLIGHT_LIFETIME_SECONDS,
                **common_fields,
            )

        if shape == "label":
            return PlannedDrawing(
                kind="label",
                text=drawing_command.text,
                text_anchor=self._screen_point(screen_capture, drawing_command.anchor),
                duration=LABEL_POP_SECONDS,
                **common_fields,
            )
        return None


def _pen_seconds(strokes: list[Stroke]) -> float:
    total_length = sum(stroke_length(stroke) for stroke in strokes)
    return min(LONGEST_STROKE_SECONDS, max(SHORTEST_STROKE_SECONDS, total_length / PEN_SPEED_IN_PIXELS_PER_SECOND))
