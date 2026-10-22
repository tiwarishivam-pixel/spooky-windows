"""
Turns Claude's drawing commands into drawings on the real screen, each with
its place, look and moment to appear.

Two coordinate spaces come in:
  - screenshot pixels, for marks on the user's own content (loops, arrows,
    highlights, a spotlight, a zoom lens);
  - the glass board's 1000 x 625 grid, for things that aren't on the screen
    at all (a formula derived step by step, a graph, a diagram). The board is
    placed automatically in the emptiest spot near what it explains.

Planning runs on the response thread. It only uses QImage and plain data, no
widgets, so it is safe there. The result is a list of PlannedDrawing that the
DrawingBoard (main thread) paints.
"""

import math
import random
from dataclasses import dataclass, field, replace
from typing import Callable

import numpy
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage

from spooky.ai.drawing_script_parser import DrawingCommand
from spooky.ai.point_tag_parser import map_screenshot_point_to_screen_point
from spooky.ai.safe_math_expression import UnsafeExpressionError, compile_function_of_x
from spooky.screen.screen_capture import ScreenCapture
from spooky.ui.board_placement import busyness_map_from_grey, choose_board_rectangle
from spooky.ui.hand_drawn_strokes import (
    Point,
    Stroke,
    arrowhead_strokes,
    hand_drawn_box,
    hand_drawn_loop,
    hand_drawn_path,
    resample_polyline,
    stroke_length,
)
from spooky.ui.math_rendering import render_math_image

# Bright inks that stay readable on light and dark apps alike.
DRAWING_COLORS = {
    "red": QColor("#FF3B30"),
    "blue": QColor("#2F80FF"),
    "green": QColor("#2ECC71"),
    "yellow": QColor("#FFD60A"),
    "orange": QColor("#FF9500"),
    "purple": QColor("#B15CFF"),
    "pink": QColor("#FF2D78"),
    "cyan": QColor("#2EE6FF"),
    "white": QColor("#FFFFFF"),
    "black": QColor("#151515"),
}
STROKE_WIDTHS_IN_PIXELS = {"thin": 2.5, "normal": 4.0, "thick": 6.5}
TEXT_SIZES_IN_PIXELS = {"small": 20, "medium": 28, "large": 40}
MATH_SIZES_IN_PIXELS = {"small": 22, "medium": 30, "large": 42}

# The board's own coordinate grid, which Claude draws on.
BOARD_GRID_WIDTH = 1000.0
BOARD_GRID_HEIGHT = 625.0
BOARD_WIDTH_SHARE = {"medium": 0.38, "large": 0.5}
BOARD_MINIMUM_WIDTH_IN_PIXELS = 420
BOARD_TITLE_BAND_IN_PIXELS = 48
BOARD_INNER_MARGIN_IN_PIXELS = 20
BOARD_REVEAL_SECONDS = 0.45
# The frosted backdrop: the screenshot under the board, shrunk this much and blown up again.
BOARD_BLUR_SHRINK_FACTOR = 14

# How fast the pen moves, and limits so short marks are still visible being
# drawn and long routes don't hold up the next drawing for ages.
PEN_SPEED_IN_PIXELS_PER_SECOND = 1000.0
SHORTEST_STROKE_SECONDS = 0.3
LONGEST_STROKE_SECONDS = 1.4
SECONDS_PER_HANDWRITTEN_CHARACTER = 0.045
SECONDS_PER_FORMULA_CHARACTER = 0.03
LONGEST_FORMULA_SECONDS = 1.6
HIGHLIGHT_SWIPE_SECONDS = 0.35
POP_IN_SECONDS = 0.3
SPOTLIGHT_FADE_SECONDS = 0.45
# A short pause between drawings, like a pen lifting off the board.
PAUSE_BETWEEN_DRAWINGS_SECONDS = 0.08

STEP_BADGE_RADIUS_IN_PIXELS = 15.0
CALLOUT_GAP_BEFORE_TARGET_IN_PIXELS = 16.0
PLOT_SAMPLE_COUNT = 280
ZOOM_LENS_MAXIMUM_DIAMETER_IN_PIXELS = 340.0


@dataclass
class PlannedDrawing:
    """One drawing, mapped onto the real screen and given its moment to appear."""

    # "strokes", "highlight", "text", "image", "badge", "spotlight", "board" or "clear".
    kind: str
    # Qt logical geometry of the monitor it is drawn on.
    screen_geometry: QRect
    start_time: float
    duration: float
    color_name: str = "red"
    pen_width: float = STROKE_WIDTHS_IN_PIXELS["normal"]
    # Global logical coordinates from here on.
    strokes: list[Stroke] = field(default_factory=list)
    # highlight / spotlight / board: left, top, right, bottom.
    box: tuple[float, float, float, float] | None = None
    text: str = ""
    text_anchor: Point | None = None
    text_pixel_size: int = TEXT_SIZES_IN_PIXELS["medium"]
    # image (typeset maths, zoom lens): the picture and where it goes (left, top, width, height).
    image: QImage | None = None
    image_rectangle: tuple[float, float, float, float] | None = None
    # "plate": maths on a small glass chip; "lens": a round magnifier; "": bare.
    image_frame: str = ""
    # badge: centre, radius and number ("" for a plain dot).
    badge_center: Point | None = None
    badge_radius: float = STEP_BADGE_RADIUS_IN_PIXELS
    badge_label: str = ""
    # board: heading and frosted backdrop.
    board_title: str = ""
    board_backdrop: QImage | None = None
    # Board things stay put when the page scrolls; marks on the page move with it.
    is_fixed_to_screen: bool = False

    @property
    def end_time(self) -> float:
        return self.start_time + self.duration

    def progress_at(self, current_time: float) -> float:
        if self.duration <= 0:
            return 1.0
        return max(0.0, min(1.0, (current_time - self.start_time) / self.duration))


def move_planned_drawing(planned_drawing: PlannedDrawing, moved_x: float, moved_y: float) -> None:
    """Shifts a drawing that sits on the page's content (board drawings stay where they are)."""
    if planned_drawing.is_fixed_to_screen:
        return
    planned_drawing.strokes = [
        [(point_x + moved_x, point_y + moved_y) for point_x, point_y in stroke] for stroke in planned_drawing.strokes
    ]
    if planned_drawing.box is not None:
        left, top, right, bottom = planned_drawing.box
        planned_drawing.box = (left + moved_x, top + moved_y, right + moved_x, bottom + moved_y)
    if planned_drawing.text_anchor is not None:
        planned_drawing.text_anchor = (planned_drawing.text_anchor[0] + moved_x, planned_drawing.text_anchor[1] + moved_y)
    if planned_drawing.image_rectangle is not None:
        left, top, width, height = planned_drawing.image_rectangle
        planned_drawing.image_rectangle = (left + moved_x, top + moved_y, width, height)
    if planned_drawing.badge_center is not None:
        planned_drawing.badge_center = (planned_drawing.badge_center[0] + moved_x, planned_drawing.badge_center[1] + moved_y)


# MARK: - Planning


def plan_drawings(
    drawing_commands: list[DrawingCommand],
    resolve_screen_capture: Callable[[int | None], ScreenCapture],
    speech_start_time: float,
    seconds_into_speech_for_character: Callable[[int], float],
) -> list[PlannedDrawing]:
    """
    Turns Claude's commands (tied to words) into drawings on the real screen
    with start times. Drawings never overlap in time: each starts at its words,
    or right after the previous one if that is still being drawn, the way a
    teacher draws one thing at a time.
    """
    return DrawingPlanSession(resolve_screen_capture).plan_piece(
        drawing_commands, speech_start_time, seconds_into_speech_for_character
    )


class DrawingPlanSession:
    """
    Plans one answer's visuals piece by piece, as each piece of speech starts
    (the reply is spoken while Claude is still writing it). Keeps what must
    carry across pieces: the one board, and the end of the last drawing, so a
    new piece never starts drawing over one still in progress.
    """

    def __init__(self, resolve_screen_capture: Callable[[int | None], ScreenCapture]) -> None:
        self.planner = _DrawingPlanner([], resolve_screen_capture)
        self.previous_drawing_end_time = -math.inf
        self.planned_command_count = 0

    def plan_piece(
        self,
        drawing_commands: list[DrawingCommand],
        speech_start_time: float,
        seconds_into_speech_for_character: Callable[[int], float],
    ) -> list[PlannedDrawing]:
        # Every command so far counts when placing the board, so it keeps clear of them.
        self.planner.drawing_commands.extend(drawing_commands)
        planned_drawings: list[PlannedDrawing] = []
        for drawing_command in drawing_commands:
            words_start_time = speech_start_time + seconds_into_speech_for_character(
                drawing_command.speech_character_offset
            )
            start_time = max(words_start_time, self.previous_drawing_end_time)
            # Same command, same wobble: seeded so a redraw never shimmers.
            random_generator = random.Random(self.planned_command_count * 7919 + len(drawing_command.shape))
            self.planned_command_count += 1
            for planned_drawing in self.planner.plan_command(drawing_command, start_time, random_generator):
                planned_drawings.append(planned_drawing)
                if planned_drawing.kind != "clear":
                    start_time = max(start_time, planned_drawing.end_time)
                    self.previous_drawing_end_time = planned_drawing.end_time + PAUSE_BETWEEN_DRAWINGS_SECONDS
        return planned_drawings


class _DrawingPlanner:
    def __init__(
        self, drawing_commands: list[DrawingCommand], resolve_screen_capture: Callable[[int | None], ScreenCapture]
    ) -> None:
        self.drawing_commands = drawing_commands
        self.resolve_screen_capture = resolve_screen_capture
        # Set once the board is planned: its content area (left, top, width, height) and screen.
        self.board_content_rectangle: tuple[float, float, float, float] | None = None
        self.board_screen_capture: ScreenCapture | None = None
        # The whole board, glass edge included: left, top, right, bottom.
        self.board_box: tuple[float, float, float, float] | None = None

    # MARK: Coordinates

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

    def _board_point(self, board_grid_point: Point) -> Point:
        content_left, content_top, content_width, content_height = self.board_content_rectangle
        return (
            content_left + max(0.0, min(BOARD_GRID_WIDTH, board_grid_point[0])) / BOARD_GRID_WIDTH * content_width,
            content_top + max(0.0, min(BOARD_GRID_HEIGHT, board_grid_point[1])) / BOARD_GRID_HEIGHT * content_height,
        )

    def _point(self, drawing_command: DrawingCommand, raw_point: Point) -> Point:
        if drawing_command.is_on_board and self.board_content_rectangle is not None:
            return self._board_point(raw_point)
        return self._screen_point(self._screen_capture_for(drawing_command), raw_point)

    def _box(self, drawing_command: DrawingCommand, raw_box) -> tuple[float, float, float, float]:
        left, top = self._point(drawing_command, (raw_box[0], raw_box[1]))
        right, bottom = self._point(drawing_command, (raw_box[2], raw_box[3]))
        return (left, top, right, bottom)

    def _screen_capture_for(self, drawing_command: DrawingCommand) -> ScreenCapture:
        if drawing_command.is_on_board and self.board_screen_capture is not None:
            return self.board_screen_capture
        return self.resolve_screen_capture(drawing_command.screen_number)

    def _base_fields(self, drawing_command: DrawingCommand, start_time: float) -> dict:
        return {
            "screen_geometry": QRect(self._screen_capture_for(drawing_command).screen_geometry),
            "start_time": start_time,
            "color_name": drawing_command.color,
            "pen_width": STROKE_WIDTHS_IN_PIXELS[drawing_command.stroke_width],
            "is_fixed_to_screen": drawing_command.is_on_board,
        }

    # MARK: Commands

    def plan_command(
        self, drawing_command: DrawingCommand, start_time: float, random_generator: random.Random
    ) -> list[PlannedDrawing]:
        planned: list[PlannedDrawing] = []
        needs_board = drawing_command.is_on_board or drawing_command.shape in ("board", "link")
        if needs_board and self.board_content_rectangle is None:
            board_command = drawing_command if drawing_command.shape == "board" else DrawingCommand(shape="board")
            planned.append(self._plan_board(board_command, start_time))
            start_time = planned[-1].end_time
            if drawing_command.shape == "board":
                return planned
        elif drawing_command.shape == "board":
            return []  # one board per answer; a second "board" command adds nothing

        shape_planner = getattr(self, f"_plan_{drawing_command.shape}", None)
        if shape_planner is None:
            return planned
        planned.extend(shape_planner(drawing_command, start_time, random_generator))
        return planned

    def _plan_clear(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        return [PlannedDrawing(kind="clear", duration=0.0, **self._base_fields(drawing_command, start_time))]

    def _strokes_drawing(self, drawing_command, start_time, strokes: list[Stroke]) -> PlannedDrawing:
        total_length = sum(stroke_length(stroke) for stroke in strokes)
        duration = min(LONGEST_STROKE_SECONDS, max(SHORTEST_STROKE_SECONDS, total_length / PEN_SPEED_IN_PIXELS_PER_SECOND))
        return PlannedDrawing(kind="strokes", strokes=strokes, duration=duration, **self._base_fields(drawing_command, start_time))

    def _plan_line(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        return self._plan_path(drawing_command, start_time, random_generator, is_curved=False, has_arrowhead=False)

    def _plan_curve(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        return self._plan_path(drawing_command, start_time, random_generator, is_curved=True, has_arrowhead=False)

    def _plan_arrow(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        # With several points the arrow bends through them; with two it is straight.
        return self._plan_path(
            drawing_command, start_time, random_generator, is_curved=len(drawing_command.points) > 2, has_arrowhead=True
        )

    def _plan_path(self, drawing_command, start_time, random_generator, is_curved: bool, has_arrowhead: bool):
        screen_points = [self._point(drawing_command, point) for point in drawing_command.points]
        main_stroke = hand_drawn_path(screen_points, is_curved, random_generator)
        strokes = [main_stroke]
        if has_arrowhead and stroke_length(main_stroke) > 4:
            pen_width = STROKE_WIDTHS_IN_PIXELS[drawing_command.stroke_width]
            strokes.extend(arrowhead_strokes(main_stroke, head_length=10.0 + 2.0 * pen_width))
        return [self._strokes_drawing(drawing_command, start_time, strokes)]

    def _plan_ellipse(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        loop = hand_drawn_loop(self._box(drawing_command, drawing_command.box), random_generator)
        return [self._strokes_drawing(drawing_command, start_time, [loop])]

    def _plan_rect(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        sides = hand_drawn_box(self._box(drawing_command, drawing_command.box), random_generator)
        return [self._strokes_drawing(drawing_command, start_time, sides)]

    def _plan_highlight(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        return [
            PlannedDrawing(
                kind="highlight",
                box=self._box(drawing_command, drawing_command.box),
                duration=HIGHLIGHT_SWIPE_SECONDS,
                **self._base_fields(drawing_command, start_time),
            )
        ]

    def _plan_spotlight(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        return [
            PlannedDrawing(
                kind="spotlight",
                box=self._box(drawing_command, drawing_command.box),
                duration=SPOTLIGHT_FADE_SECONDS,
                **self._base_fields(drawing_command, start_time),
            )
        ]

    def _text_drawing(self, drawing_command, start_time, note_text: str, anchor: Point, pixel_size: int) -> PlannedDrawing:
        return PlannedDrawing(
            kind="text",
            text=note_text,
            text_anchor=anchor,
            text_pixel_size=pixel_size,
            duration=max(SHORTEST_STROKE_SECONDS, len(note_text) * SECONDS_PER_HANDWRITTEN_CHARACTER),
            **self._base_fields(drawing_command, start_time),
        )

    def _plan_text(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        return [
            self._text_drawing(
                drawing_command,
                start_time,
                drawing_command.text,
                self._point(drawing_command, drawing_command.anchor),
                TEXT_SIZES_IN_PIXELS[drawing_command.text_size],
            )
        ]

    def _plan_math(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        anchor = self._point(drawing_command, drawing_command.anchor)
        pixel_size = MATH_SIZES_IN_PIXELS[drawing_command.text_size]
        screen_capture = self._screen_capture_for(drawing_command)
        formula_image = render_math_image(
            drawing_command.latex, pixel_size, DRAWING_COLORS[drawing_command.color], screen_capture.device_pixel_ratio
        )
        if formula_image is None:
            # Not valid maths: write it by hand instead of dropping it.
            return [self._text_drawing(drawing_command, start_time, drawing_command.latex, anchor, pixel_size)]
        logical_width = formula_image.width() / formula_image.devicePixelRatio()
        logical_height = formula_image.height() / formula_image.devicePixelRatio()
        return [
            PlannedDrawing(
                kind="image",
                image=formula_image,
                image_rectangle=(anchor[0], anchor[1] - logical_height / 2, logical_width, logical_height),
                # On the screen a formula sits on a small glass chip so it reads over anything; the board already is glass.
                image_frame="" if drawing_command.is_on_board else "plate",
                duration=min(LONGEST_FORMULA_SECONDS, max(SHORTEST_STROKE_SECONDS, len(drawing_command.latex) * SECONDS_PER_FORMULA_CHARACTER)),
                **self._base_fields(drawing_command, start_time),
            )
        ]

    def _plan_step(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        return [
            PlannedDrawing(
                kind="badge",
                badge_center=self._point(drawing_command, drawing_command.anchor),
                badge_label=str(drawing_command.step_number),
                duration=POP_IN_SECONDS,
                **self._base_fields(drawing_command, start_time),
            )
        ]

    def _plan_callout(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        target = self._point(drawing_command, drawing_command.target)
        note_anchor = self._point(drawing_command, drawing_command.anchor)
        leader_start = (note_anchor[0] - 8, note_anchor[1])
        # The leader stops just short of the target, ending in a small ring there,
        # so it points at the thing without covering it.
        leader_length = math.hypot(target[0] - leader_start[0], target[1] - leader_start[1]) or 1.0
        stop_short = min(CALLOUT_GAP_BEFORE_TARGET_IN_PIXELS, leader_length / 3)
        leader_end = (
            target[0] - (target[0] - leader_start[0]) / leader_length * stop_short,
            target[1] - (target[1] - leader_start[1]) / leader_length * stop_short,
        )
        leader = hand_drawn_path([leader_start, leader_end], is_curved=False, random_generator=random_generator)
        end_ring = hand_drawn_loop((leader_end[0] - 3, leader_end[1] - 3, leader_end[0] + 3, leader_end[1] + 3), random_generator)
        leader_drawing = self._strokes_drawing(drawing_command, start_time, [end_ring, leader[::-1]])
        leader_drawing.pen_width = STROKE_WIDTHS_IN_PIXELS["thin"]
        note_drawing = self._text_drawing(
            drawing_command, leader_drawing.end_time, drawing_command.text, note_anchor, TEXT_SIZES_IN_PIXELS[drawing_command.text_size]
        )
        return [leader_drawing, note_drawing]

    def _plan_link(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        screen_end = self._screen_point(self._screen_capture_for(drawing_command), drawing_command.link_to_screen_point)
        # Leave the board through its edge, heading for the target, so the arrow never crosses the board's own content.
        board_end = _exit_point_of_box(self._board_point(drawing_command.link_from_board_point), screen_end, self.board_box)
        # Bow the arrow so it reads as a connection, not a line through the content.
        middle_point = ((board_end[0] + screen_end[0]) / 2, (board_end[1] + screen_end[1]) / 2 - 40)
        main_stroke = hand_drawn_path([board_end, middle_point, screen_end], is_curved=True, random_generator=random_generator)
        strokes = [main_stroke, *arrowhead_strokes(main_stroke, head_length=16)]
        link_drawing = self._strokes_drawing(drawing_command, start_time, strokes)
        link_drawing.is_fixed_to_screen = True
        return [link_drawing]

    def _plan_zoom(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        screen_capture = self._screen_capture_for(drawing_command)
        source_box = self._box(drawing_command, drawing_command.box)
        lens_center = self._point(drawing_command, drawing_command.anchor)
        source_width, source_height = source_box[2] - source_box[0], source_box[3] - source_box[1]
        lens_diameter = min(ZOOM_LENS_MAXIMUM_DIAMETER_IN_PIXELS, max(source_width, source_height) * drawing_command.zoom_scale)
        device_pixel_ratio = screen_capture.device_pixel_ratio
        screen_origin = screen_capture.screen_geometry.topLeft()
        # Square crop around the source's centre, from the full-resolution capture.
        crop_side = max(source_width, source_height) * device_pixel_ratio
        crop_center_x = ((source_box[0] + source_box[2]) / 2 - screen_origin.x()) * device_pixel_ratio
        crop_center_y = ((source_box[1] + source_box[3]) / 2 - screen_origin.y()) * device_pixel_ratio
        lens_image = screen_capture.full_resolution_image.copy(
            QRect(round(crop_center_x - crop_side / 2), round(crop_center_y - crop_side / 2), round(crop_side), round(crop_side))
        ).scaled(
            round(lens_diameter * device_pixel_ratio),
            round(lens_diameter * device_pixel_ratio),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        lens_image.setDevicePixelRatio(device_pixel_ratio)
        outline = self._strokes_drawing(drawing_command, start_time, hand_drawn_box(source_box, random_generator))
        outline.pen_width = STROKE_WIDTHS_IN_PIXELS["thin"]
        lens = PlannedDrawing(
            kind="image",
            image=lens_image,
            image_rectangle=(lens_center[0] - lens_diameter / 2, lens_center[1] - lens_diameter / 2, lens_diameter, lens_diameter),
            image_frame="lens",
            duration=POP_IN_SECONDS,
            **self._base_fields(drawing_command, outline.end_time),
        )
        return [outline, lens]

    def _plan_plot(self, drawing_command, start_time, random_generator) -> list[PlannedDrawing]:
        left, top, right, bottom = self._box(drawing_command, drawing_command.box)
        x_low, x_high = drawing_command.x_range
        y_low, y_high = drawing_command.y_range

        def to_screen(graph_x: float, graph_y: float) -> Point:
            return (
                left + (graph_x - x_low) / (x_high - x_low) * (right - left),
                bottom - (graph_y - y_low) / (y_high - y_low) * (bottom - top),
            )

        planned: list[PlannedDrawing] = []
        axis_drawing_command = _with_color(drawing_command, "white")
        # Axes cross at the origin when it is in view, otherwise run along the edges.
        axis_x = min(max(0.0, x_low), x_high)
        axis_y = min(max(0.0, y_low), y_high)
        horizontal_axis = resample_polyline([to_screen(x_low, axis_y), to_screen(x_high, axis_y)])
        vertical_axis = resample_polyline([to_screen(axis_x, y_low), to_screen(axis_x, y_high)])
        axes = self._strokes_drawing(
            axis_drawing_command,
            start_time,
            [horizontal_axis, *arrowhead_strokes(horizontal_axis, 10), vertical_axis, *arrowhead_strokes(vertical_axis, 10)],
        )
        axes.pen_width = STROKE_WIDTHS_IN_PIXELS["thin"]
        planned.append(axes)

        # A few round-number ticks per axis, all written at once.
        tick_time = axes.end_time
        for tick_value in _nice_ticks(x_low, x_high):
            if abs(tick_value - axis_x) > 1e-9:
                tick_x, tick_y = to_screen(tick_value, axis_y)
                planned.append(self._tick_label(axis_drawing_command, tick_time, _format_number(tick_value), (tick_x - 6, tick_y + 14)))
        for tick_value in _nice_ticks(y_low, y_high):
            if abs(tick_value - axis_y) > 1e-9:
                tick_x, tick_y = to_screen(axis_x, tick_value)
                planned.append(self._tick_label(axis_drawing_command, tick_time, _format_number(tick_value), (tick_x - 30, tick_y)))

        next_start_time = tick_time + 0.15
        for plot_function in drawing_command.plot_functions:
            try:
                evaluate = compile_function_of_x(plot_function.expression)
            except UnsafeExpressionError:
                continue
            x_values = numpy.linspace(x_low, x_high, PLOT_SAMPLE_COUNT)
            y_values = evaluate(x_values)
            curve_segments = _visible_curve_segments(x_values, y_values, y_low, y_high, to_screen)
            if not curve_segments:
                continue
            curve_command = _with_color(drawing_command, plot_function.color)
            curve = self._strokes_drawing(curve_command, next_start_time, curve_segments)
            curve.duration = min(1.8, max(0.6, curve.duration * 1.4))
            planned.append(curve)
            next_start_time = curve.end_time
            if plot_function.label:
                label_anchor = _label_position_for_curve(curve_segments, left, top, right, bottom)
                label = self._text_drawing(curve_command, next_start_time, plot_function.label, label_anchor, TEXT_SIZES_IN_PIXELS["small"])
                planned.append(label)
                next_start_time = label.end_time

        for plot_point in drawing_command.plot_points:
            if not (x_low <= plot_point.x <= x_high and y_low <= plot_point.y <= y_high):
                continue
            point_command = _with_color(drawing_command, drawing_command.color)
            dot = PlannedDrawing(
                kind="badge",
                badge_center=to_screen(plot_point.x, plot_point.y),
                badge_radius=6.0,
                duration=POP_IN_SECONDS,
                **self._base_fields(point_command, next_start_time),
            )
            planned.append(dot)
            next_start_time = dot.end_time
            if plot_point.label:
                dot_x, dot_y = dot.badge_center
                label = self._text_drawing(point_command, next_start_time, plot_point.label, (dot_x + 10, dot_y - 16), TEXT_SIZES_IN_PIXELS["small"])
                planned.append(label)
                next_start_time = label.end_time
        return planned

    def _tick_label(self, drawing_command, start_time, label_text: str, anchor: Point) -> PlannedDrawing:
        tick_label = self._text_drawing(drawing_command, start_time, label_text, anchor, 15)
        tick_label.duration = 0.05
        return tick_label

    # MARK: Board

    def _plan_board(self, board_command: DrawingCommand, start_time: float) -> PlannedDrawing:
        screen_capture = self.resolve_screen_capture(board_command.screen_number)
        available = screen_capture.available_geometry or screen_capture.screen_geometry
        screen_area = (float(available.x()), float(available.y()), float(available.width()), float(available.height()))

        board_width = max(BOARD_MINIMUM_WIDTH_IN_PIXELS, available.width() * BOARD_WIDTH_SHARE[board_command.board_size])
        has_title = bool(board_command.title)
        title_band = BOARD_TITLE_BAND_IN_PIXELS if has_title else BOARD_INNER_MARGIN_IN_PIXELS
        content_width = board_width - 2 * BOARD_INNER_MARGIN_IN_PIXELS
        board_height = title_band + content_width * BOARD_GRID_HEIGHT / BOARD_GRID_WIDTH + BOARD_INNER_MARGIN_IN_PIXELS

        # Keep clear of everything the answer marks on the screen, and of what it is about.
        subject_boxes = []
        if board_command.near_box is not None:
            subject_boxes.append(self._screen_box_of(screen_capture, board_command.near_box))
        for other_command in self.drawing_commands:
            if not other_command.is_on_board and other_command.shape not in ("board", "link", "clear"):
                command_extent = self._screen_extent_of(other_command)
                if command_extent is not None:
                    subject_boxes.append(command_extent)

        board_rectangle = choose_board_rectangle(
            screen_area, board_width, board_height, subject_boxes, _busyness_of(screen_capture, available)
        )
        board_left, board_top, board_width, board_height = board_rectangle
        content_width = board_width - 2 * BOARD_INNER_MARGIN_IN_PIXELS
        self.board_content_rectangle = (
            board_left + BOARD_INNER_MARGIN_IN_PIXELS,
            board_top + title_band,
            content_width,
            board_height - title_band - BOARD_INNER_MARGIN_IN_PIXELS,
        )
        self.board_screen_capture = screen_capture
        self.board_box = (board_left, board_top, board_left + board_width, board_top + board_height)
        return PlannedDrawing(
            kind="board",
            screen_geometry=QRect(screen_capture.screen_geometry),
            start_time=start_time,
            duration=BOARD_REVEAL_SECONDS,
            box=(board_left, board_top, board_left + board_width, board_top + board_height),
            board_title=board_command.title,
            board_backdrop=_frosted_backdrop(screen_capture, board_rectangle),
            is_fixed_to_screen=True,
        )

    def _screen_box_of(self, screen_capture: ScreenCapture, screenshot_box) -> tuple[float, float, float, float]:
        left, top = self._screen_point(screen_capture, (screenshot_box[0], screenshot_box[1]))
        right, bottom = self._screen_point(screen_capture, (screenshot_box[2], screenshot_box[3]))
        return (left, top, right, bottom)

    def _screen_extent_of(self, drawing_command: DrawingCommand):
        """The area a screen-space command covers, padded a little, in logical pixels."""
        screen_capture = self.resolve_screen_capture(drawing_command.screen_number)
        raw_points = list(drawing_command.points)
        if drawing_command.box is not None:
            raw_points += [(drawing_command.box[0], drawing_command.box[1]), (drawing_command.box[2], drawing_command.box[3])]
        for single_point in (drawing_command.anchor, drawing_command.target):
            if single_point is not None:
                raw_points.append(single_point)
        if not raw_points:
            return None
        screen_points = [self._screen_point(screen_capture, raw_point) for raw_point in raw_points]
        padding = 24.0
        return (
            min(point[0] for point in screen_points) - padding,
            min(point[1] for point in screen_points) - padding,
            max(point[0] for point in screen_points) + padding,
            max(point[1] for point in screen_points) + padding,
        )


# MARK: - Helpers


def _with_color(drawing_command: DrawingCommand, color_name: str) -> DrawingCommand:
    return replace(drawing_command, color=color_name)


def _busyness_of(screen_capture: ScreenCapture, available: QRect) -> numpy.ndarray | None:
    """How busy each part of the usable screen area looks, from the screenshot."""
    if screen_capture.full_resolution_image.isNull():
        return None
    device_pixel_ratio = screen_capture.device_pixel_ratio
    screen_origin = screen_capture.screen_geometry.topLeft()
    available_in_capture = QRect(
        round((available.x() - screen_origin.x()) * device_pixel_ratio),
        round((available.y() - screen_origin.y()) * device_pixel_ratio),
        round(available.width() * device_pixel_ratio),
        round(available.height() * device_pixel_ratio),
    )
    small_grey = (
        screen_capture.full_resolution_image.copy(available_in_capture)
        .scaled(160, 90, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        .convertToFormat(QImage.Format.Format_Grayscale8)
    )
    bytes_per_line = small_grey.bytesPerLine()
    raw_bytes = numpy.frombuffer(small_grey.constBits(), dtype=numpy.uint8, count=bytes_per_line * small_grey.height())
    grey_values = raw_bytes.reshape(small_grey.height(), bytes_per_line)[:, : small_grey.width()]
    return busyness_map_from_grey(grey_values)


def _frosted_backdrop(screen_capture: ScreenCapture, board_rectangle) -> QImage | None:
    """The screenshot under the board, heavily blurred, so the board looks like frosted glass."""
    if screen_capture.full_resolution_image.isNull():
        return None
    board_left, board_top, board_width, board_height = board_rectangle
    device_pixel_ratio = screen_capture.device_pixel_ratio
    screen_origin = screen_capture.screen_geometry.topLeft()
    area_in_capture = QRect(
        round((board_left - screen_origin.x()) * device_pixel_ratio),
        round((board_top - screen_origin.y()) * device_pixel_ratio),
        round(board_width * device_pixel_ratio),
        round(board_height * device_pixel_ratio),
    )
    behind_board = screen_capture.full_resolution_image.copy(area_in_capture)
    shrunk = behind_board.scaled(
        max(1, area_in_capture.width() // BOARD_BLUR_SHRINK_FACTOR),
        max(1, area_in_capture.height() // BOARD_BLUR_SHRINK_FACTOR),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return shrunk.scaled(
        round(board_width), round(board_height), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
    )


def _exit_point_of_box(inside_point: Point, outside_point: Point, box) -> Point:
    """Where the straight line from a point inside the box towards a point outside it crosses the box's edge."""
    if box is None:
        return inside_point
    left, top, right, bottom = box
    direction_x, direction_y = outside_point[0] - inside_point[0], outside_point[1] - inside_point[1]
    exit_distances = []
    if direction_x < 0:
        exit_distances.append((left - inside_point[0]) / direction_x)
    if direction_x > 0:
        exit_distances.append((right - inside_point[0]) / direction_x)
    if direction_y < 0:
        exit_distances.append((top - inside_point[1]) / direction_y)
    if direction_y > 0:
        exit_distances.append((bottom - inside_point[1]) / direction_y)
    exit_fraction = min((distance for distance in exit_distances if distance >= 0), default=0.0)
    exit_fraction = min(1.0, exit_fraction)
    return (inside_point[0] + direction_x * exit_fraction, inside_point[1] + direction_y * exit_fraction)


def _nice_ticks(low: float, high: float, wanted_count: int = 5) -> list[float]:
    """Round tick values (1, 2 or 5 times a power of ten apart) covering the range."""
    span = high - low
    raw_step = span / wanted_count
    magnitude = 10 ** math.floor(math.log10(raw_step))
    step = next(multiple * magnitude for multiple in (1, 2, 5, 10) if multiple * magnitude >= raw_step)
    first_tick = math.ceil(low / step) * step
    ticks = []
    tick_value = first_tick
    while tick_value <= high + 1e-9:
        ticks.append(round(tick_value, 10))
        tick_value += step
    return ticks


def _format_number(value: float) -> str:
    return str(int(round(value))) if abs(value - round(value)) < 1e-9 else f"{value:g}"


def _visible_curve_segments(x_values, y_values, y_low: float, y_high: float, to_screen) -> list[Stroke]:
    """The curve split into pieces that stay inside the graph (gaps where it leaves the range or jumps to infinity)."""
    segments: list[Stroke] = []
    current_segment: Stroke = []
    for graph_x, graph_y in zip(x_values, y_values):
        if numpy.isfinite(graph_y) and y_low <= graph_y <= y_high:
            current_segment.append(to_screen(float(graph_x), float(graph_y)))
        elif current_segment:
            if len(current_segment) > 1:
                segments.append(current_segment)
            current_segment = []
    if len(current_segment) > 1:
        segments.append(current_segment)
    return segments


def _label_position_for_curve(curve_segments: list[Stroke], left: float, top: float, right: float, bottom: float) -> Point:
    """Near the end of the curve, nudged inside the graph."""
    end_x, end_y = curve_segments[-1][-1]
    return (min(end_x - 90, right - 120), max(top + 14, min(bottom - 14, end_y - 18)))
