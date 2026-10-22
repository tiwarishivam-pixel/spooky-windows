"""
Parses the <draw>{...}</draw> tags Claude puts in its spoken reply when it
explains something visually, like a teacher at a whiteboard.

Each tag sits right before the words it illustrates, so besides the drawing
itself we record where in the spoken text it appeared. The speech's character
timings then tell us the exact moment to start drawing it.

Coordinates are screenshot pixels, except for shapes marked "on": "board",
which use the glass board's own 1000 x 625 grid (see ui/drawing_board.py).

Kept free of Qt so it can be unit-tested without a display.
"""

import json
import logging
import re
from dataclasses import dataclass, field, replace

from spooky.ai.safe_math_expression import UnsafeExpressionError, compile_function_of_x

logger = logging.getLogger(__name__)

# Also matches an unclosed tag at the very end, so a reply cut off mid-drawing
# never gets its JSON read out loud.
DRAW_TAG_PATTERN = re.compile(r"<draw>(.*?)(?:</draw>|\Z)", re.DOTALL)

STROKE_SHAPES = {"line", "curve", "arrow"}
BOX_SHAPES = {"ellipse", "rect", "highlight", "spotlight"}
SUPPORTED_SHAPES = STROKE_SHAPES | BOX_SHAPES | {
    "text", "clear", "board", "math", "plot", "callout", "step", "zoom", "link",
}
SUPPORTED_COLORS = {"red", "blue", "green", "yellow", "orange", "purple", "pink", "white", "black", "cyan"}
SUPPORTED_STROKE_WIDTHS = {"thin", "normal", "thick"}
SUPPORTED_TEXT_SIZES = {"small", "medium", "large"}
SUPPORTED_BOARD_SIZES = {"medium", "large"}
MAXIMUM_TEXT_LENGTH = 80
MAXIMUM_PLOT_FUNCTIONS = 4
MAXIMUM_PLOT_POINTS = 8

Point = tuple[float, float]


@dataclass(frozen=True)
class PlotFunction:
    expression: str
    color: str
    label: str


@dataclass(frozen=True)
class PlotPoint:
    x: float
    y: float
    label: str


@dataclass(frozen=True)
class DrawingCommand:
    shape: str
    # line / curve / arrow: the points the stroke passes through.
    points: tuple[Point, ...] = ()
    # ellipse / rect / highlight / spotlight / plot / zoom source: left, top, right, bottom.
    box: tuple[float, float, float, float] | None = None
    # text / math / step / callout note / zoom lens centre: where it goes.
    anchor: Point | None = None
    text: str = ""
    latex: str = ""
    text_size: str = "medium"
    color: str = "red"
    stroke_width: str = "normal"
    # True: coordinates are on the glass board's 1000 x 625 grid, not the screenshot.
    is_on_board: bool = False
    # callout: the point the note's leader line ends on.
    target: Point | None = None
    # step: the number in the badge.
    step_number: int = 1
    # zoom: how much the lens magnifies.
    zoom_scale: float = 2.0
    # board: its heading, size, and the screen area it explains (kept clear).
    title: str = ""
    board_size: str = "medium"
    near_box: tuple[float, float, float, float] | None = None
    # link: from a point on the board to a point on the screen.
    link_from_board_point: Point | None = None
    link_to_screen_point: Point | None = None
    # plot: axis ranges, curves and marked points (in graph units).
    x_range: tuple[float, float] = (-10.0, 10.0)
    y_range: tuple[float, float] = (-10.0, 10.0)
    plot_functions: tuple[PlotFunction, ...] = ()
    plot_points: tuple[PlotPoint, ...] = ()
    # 1-based screen number, or None for the cursor's screen.
    screen_number: int | None = None
    # Index into the spoken text where the tag appeared: draw when speech gets here.
    speech_character_offset: int = 0


@dataclass(frozen=True)
class DrawingScriptParseResult:
    # The reply with every <draw> tag removed. This is what gets spoken.
    spoken_text: str
    drawing_commands: list[DrawingCommand] = field(default_factory=list)


def parse_drawing_script(response_text: str) -> DrawingScriptParseResult:
    spoken_text = ""
    drawing_commands: list[DrawingCommand] = []
    previous_tag_end = 0

    for tag_match in DRAW_TAG_PATTERN.finditer(response_text):
        spoken_text = _append_spoken_text(spoken_text, response_text[previous_tag_end : tag_match.start()])
        previous_tag_end = tag_match.end()
        # The tag's drawing goes with the words after it, which start after the joining space.
        speech_character_offset = len(spoken_text) + (1 if spoken_text else 0)
        for command_dictionary in _decode_command_dictionaries(tag_match.group(1)):
            drawing_command = _build_drawing_command(command_dictionary, speech_character_offset)
            if drawing_command is not None:
                drawing_commands.append(drawing_command)

    spoken_text = _append_spoken_text(spoken_text, response_text[previous_tag_end:]).strip()
    clamped_commands = [
        replace(command, speech_character_offset=min(command.speech_character_offset, len(spoken_text)))
        for command in drawing_commands
    ]
    return DrawingScriptParseResult(spoken_text=spoken_text, drawing_commands=clamped_commands)


def _append_spoken_text(spoken_text: str, text_segment: str) -> str:
    collapsed_segment = re.sub(r"\s+", " ", text_segment).strip()
    if not collapsed_segment:
        return spoken_text
    if not spoken_text:
        return collapsed_segment
    return f"{spoken_text} {collapsed_segment}"


def _decode_command_dictionaries(tag_body: str) -> list[dict]:
    """A tag holds one JSON object or a list of them."""
    try:
        decoded_value = json.loads(tag_body.strip())
    except json.JSONDecodeError:
        logger.info("Skipping a drawing with malformed JSON: %r", tag_body[:120])
        return []
    if isinstance(decoded_value, dict):
        return [decoded_value]
    if isinstance(decoded_value, list):
        return [item for item in decoded_value if isinstance(item, dict)]
    return []


def _choice(raw_value, allowed_values: set[str], default_value: str) -> str:
    value = str(raw_value if raw_value is not None else default_value).lower()
    return value if value in allowed_values else default_value


def _build_drawing_command(command_dictionary: dict, speech_character_offset: int) -> DrawingCommand | None:
    shape = str(command_dictionary.get("shape", "")).lower()
    if shape not in SUPPORTED_SHAPES:
        logger.info("Skipping a drawing with unknown shape %r", shape)
        return None

    common_fields = {
        "shape": shape,
        "color": _choice(command_dictionary.get("color"), SUPPORTED_COLORS, "red"),
        "stroke_width": _choice(command_dictionary.get("width"), SUPPORTED_STROKE_WIDTHS, "normal"),
        "text_size": _choice(command_dictionary.get("size"), SUPPORTED_TEXT_SIZES, "medium"),
        "is_on_board": str(command_dictionary.get("on", "")).lower() == "board",
        "screen_number": _read_screen_number(command_dictionary.get("screen")),
        "speech_character_offset": speech_character_offset,
    }
    builder = _SHAPE_BUILDERS.get(shape, _build_simple_shape)
    return builder(shape, command_dictionary, common_fields)


def _skip(reason: str) -> None:
    logger.info("Skipping a drawing: %s", reason)
    return None


def _build_simple_shape(shape: str, command_dictionary: dict, common_fields: dict) -> DrawingCommand | None:
    if shape == "clear":
        return DrawingCommand(**common_fields)
    if shape in STROKE_SHAPES:
        points = _read_points(command_dictionary.get("points"))
        if len(points) < 2:
            return _skip(f"a {shape} needs at least two points")
        return DrawingCommand(points=points, **common_fields)
    if shape in BOX_SHAPES:
        box = _read_box(command_dictionary.get("box"))
        if box is None:
            return _skip(f"a {shape} needs a valid box")
        return DrawingCommand(box=box, **common_fields)
    # text
    anchor = _read_point(command_dictionary.get("at"))
    note_text = str(command_dictionary.get("text", "")).strip()[:MAXIMUM_TEXT_LENGTH]
    if anchor is None or not note_text:
        return _skip("a text note needs a position and text")
    return DrawingCommand(anchor=anchor, text=note_text, **common_fields)


def _build_board(shape: str, command_dictionary: dict, common_fields: dict) -> DrawingCommand:
    common_fields["is_on_board"] = False
    return DrawingCommand(
        title=str(command_dictionary.get("title", "")).strip()[:MAXIMUM_TEXT_LENGTH],
        board_size=_choice(command_dictionary.get("size"), SUPPORTED_BOARD_SIZES, "medium"),
        near_box=_read_box(command_dictionary.get("near")),
        **common_fields,
    )


def _build_math(shape: str, command_dictionary: dict, common_fields: dict) -> DrawingCommand | None:
    anchor = _read_point(command_dictionary.get("at"))
    latex = str(command_dictionary.get("latex", command_dictionary.get("text", ""))).strip()[:200]
    if anchor is None or not latex:
        return _skip("maths needs a position and a formula")
    return DrawingCommand(anchor=anchor, latex=latex, **common_fields)


def _build_plot(shape: str, command_dictionary: dict, common_fields: dict) -> DrawingCommand | None:
    box = _read_box(command_dictionary.get("box"))
    if box is None:
        return _skip("a plot needs a valid box")
    x_range = _read_range(command_dictionary.get("x"), (-10.0, 10.0))
    y_range = _read_range(command_dictionary.get("y"), (-10.0, 10.0))

    plot_functions: list[PlotFunction] = []
    raw_functions = command_dictionary.get("functions") or []
    for raw_function in raw_functions[:MAXIMUM_PLOT_FUNCTIONS] if isinstance(raw_functions, list) else []:
        if not isinstance(raw_function, dict):
            continue
        expression = str(raw_function.get("f", "")).strip()
        try:
            compile_function_of_x(expression)
        except UnsafeExpressionError as error:
            logger.info("Skipping a graph curve %r: %s", expression, error)
            continue
        plot_functions.append(
            PlotFunction(
                expression=expression,
                color=_choice(raw_function.get("color"), SUPPORTED_COLORS, "cyan"),
                label=str(raw_function.get("label", "")).strip()[:MAXIMUM_TEXT_LENGTH],
            )
        )

    plot_points: list[PlotPoint] = []
    raw_points = command_dictionary.get("points") or []
    for raw_point in raw_points[:MAXIMUM_PLOT_POINTS] if isinstance(raw_points, list) else []:
        if not isinstance(raw_point, dict):
            continue
        try:
            plot_points.append(
                PlotPoint(
                    x=float(raw_point["x"]),
                    y=float(raw_point["y"]),
                    label=str(raw_point.get("label", "")).strip()[:MAXIMUM_TEXT_LENGTH],
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return DrawingCommand(
        box=box,
        x_range=x_range,
        y_range=y_range,
        plot_functions=tuple(plot_functions),
        plot_points=tuple(plot_points),
        **common_fields,
    )


def _build_callout(shape: str, command_dictionary: dict, common_fields: dict) -> DrawingCommand | None:
    target = _read_point(command_dictionary.get("target"))
    anchor = _read_point(command_dictionary.get("at"))
    note_text = str(command_dictionary.get("text", "")).strip()[:MAXIMUM_TEXT_LENGTH]
    if target is None or anchor is None or not note_text:
        return _skip("a callout needs a target, a position and text")
    return DrawingCommand(target=target, anchor=anchor, text=note_text, **common_fields)


def _build_step(shape: str, command_dictionary: dict, common_fields: dict) -> DrawingCommand | None:
    anchor = _read_point(command_dictionary.get("at"))
    if anchor is None:
        return _skip("a step badge needs a position")
    try:
        step_number = max(0, min(99, int(command_dictionary.get("number", 1))))
    except (TypeError, ValueError):
        step_number = 1
    return DrawingCommand(anchor=anchor, step_number=step_number, **common_fields)


def _build_zoom(shape: str, command_dictionary: dict, common_fields: dict) -> DrawingCommand | None:
    box = _read_box(command_dictionary.get("box"))
    anchor = _read_point(command_dictionary.get("at"))
    if box is None or anchor is None:
        return _skip("a zoom lens needs the box to magnify and where to show it")
    try:
        zoom_scale = max(1.2, min(4.0, float(command_dictionary.get("scale", 2.0))))
    except (TypeError, ValueError):
        zoom_scale = 2.0
    common_fields["is_on_board"] = False
    return DrawingCommand(box=box, anchor=anchor, zoom_scale=zoom_scale, **common_fields)


def _build_link(shape: str, command_dictionary: dict, common_fields: dict) -> DrawingCommand | None:
    from_board_point = _read_point(command_dictionary.get("from"))
    to_screen_point = _read_point(command_dictionary.get("to"))
    if from_board_point is None or to_screen_point is None:
        return _skip("a link needs a board point and a screen point")
    common_fields["is_on_board"] = False
    return DrawingCommand(link_from_board_point=from_board_point, link_to_screen_point=to_screen_point, **common_fields)


_SHAPE_BUILDERS = {
    "board": _build_board,
    "math": _build_math,
    "plot": _build_plot,
    "callout": _build_callout,
    "step": _build_step,
    "zoom": _build_zoom,
    "link": _build_link,
}


def _read_point(raw_value) -> Point | None:
    if isinstance(raw_value, (list, tuple)) and len(raw_value) == 2:
        try:
            return (float(raw_value[0]), float(raw_value[1]))
        except (TypeError, ValueError):
            return None
    return None


def _read_points(raw_value) -> tuple[Point, ...]:
    if not isinstance(raw_value, (list, tuple)):
        return ()
    points = [_read_point(raw_point) for raw_point in raw_value]
    return tuple(point for point in points if point is not None)


def _read_box(raw_value) -> tuple[float, float, float, float] | None:
    if not isinstance(raw_value, (list, tuple)) or len(raw_value) != 4:
        return None
    try:
        first_x, first_y, second_x, second_y = (float(value) for value in raw_value)
    except (TypeError, ValueError):
        return None
    left, right = sorted((first_x, second_x))
    top, bottom = sorted((first_y, second_y))
    if right - left < 2 or bottom - top < 2:
        return None
    return (left, top, right, bottom)


def _read_range(raw_value, default_range: tuple[float, float]) -> tuple[float, float]:
    if isinstance(raw_value, (list, tuple)) and len(raw_value) == 2:
        try:
            low, high = sorted((float(raw_value[0]), float(raw_value[1])))
        except (TypeError, ValueError):
            return default_range
        if high - low > 1e-9:
            return (low, high)
    return default_range


def _read_screen_number(raw_value) -> int | None:
    try:
        screen_number = int(raw_value)
    except (TypeError, ValueError):
        return None
    return screen_number if screen_number >= 1 else None
