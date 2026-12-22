"""
Parses the <draw>{...}</draw> tags Claude puts in its spoken reply when it
explains something by drawing right on the user's screen.

The drawing commands cover lines, curves, arrows,
rings, boxes, dashed regions, highlights and short pill labels, all in one
ink. Each tag sits right before the words it illustrates, so besides the
drawing itself we record where in the spoken text it appeared. The speech's
character timings then tell us the exact moment to start drawing it.

Coordinates are screenshot pixels, the same space as [POINT] tags.

Kept free of Qt so it can be unit-tested without a display.
"""

import json
import logging
import math
import re
from dataclasses import dataclass, field, replace

from spooky.ai.lesson_model import LessonModel, parse_model, plain_label

logger = logging.getLogger(__name__)

# Also matches an unclosed tag at the very end, so a reply cut off mid-drawing
# never gets its JSON read out loud.
DRAW_TAG_PATTERN = re.compile(r"<draw>(.*?)(?:</draw>|\Z)", re.DOTALL | re.IGNORECASE)

STROKE_SHAPES = {"line", "curve", "arrow"}
BOX_SHAPES = {"ellipse", "rect", "region", "highlight"}
SKETCH_SHAPES = STROKE_SHAPES | {"ellipse", "rect", "label"}
SUPPORTED_SHAPES = SKETCH_SHAPES | BOX_SHAPES | {"clear", "work", "sketch", "reference", "model", "focus"}
# Normalize familiar shape names before validating a drawing.
SHAPE_ALIASES = {"text": "label", "note": "label", "tag": "label", "ring": "ellipse", "circle": "ellipse", "box": "rect"}
# Labels are tags of a few words, not sentences.
MAXIMUM_LABEL_LENGTH = 32
MAXIMUM_WORK_LENGTH = 96

Point = tuple[float, float]


@dataclass(frozen=True)
class DrawingCommand:
    shape: str
    # line / curve / arrow: the points the stroke passes through.
    points: tuple[Point, ...] = ()
    # ellipse / rect / region / highlight: left, top, right, bottom.
    box: tuple[float, float, float, float] | None = None
    # label: where the pill's centre goes.
    anchor: Point | None = None
    text: str = ""
    # 1-based screen number, or None for the cursor's screen.
    screen_number: int | None = None
    # Index into the spoken text where the tag appeared: draw when speech gets here.
    speech_character_offset: int = 0
    board_side: str = "right"
    parts: tuple["DrawingCommand", ...] = ()
    model: LessonModel | None = None
    ink: str = "blue"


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
    except (ValueError, RecursionError):
        logger.info("Skipping a drawing with malformed JSON")
        return []
    if isinstance(decoded_value, dict):
        return [decoded_value]
    if isinstance(decoded_value, list):
        return [item for item in decoded_value if isinstance(item, dict)]
    return []


def _build_drawing_command(command_dictionary: dict, speech_character_offset: int) -> DrawingCommand | None:
    shape = str(command_dictionary.get("shape", "")).lower()
    shape = SHAPE_ALIASES.get(shape, shape)
    if shape not in SUPPORTED_SHAPES:
        logger.info("Skipping a drawing with an unsupported shape")
        return None
    common_fields = {
        "shape": shape,
        "screen_number": _read_screen_number(command_dictionary.get("screen")),
        "speech_character_offset": speech_character_offset,
    }

    if shape == "model":
        model = parse_model(command_dictionary)
        return DrawingCommand(model=model, **common_fields) if model else None
    if shape == "focus":
        name = plain_label(command_dictionary.get("part"), 40)
        return DrawingCommand(text=name, **common_fields) if name else None

    ink = command_dictionary.get("ink")
    if ink in ("teal", "coral", "purple"):
        common_fields["ink"] = ink
    if shape == "clear":
        return DrawingCommand(**common_fields)

    if shape in ("sketch", "reference"):
        # Only a reference already downloaded for this turn can be displayed.
        parts = []
        if shape == "sketch":
            items = command_dictionary.get("items")
            if not isinstance(items, list) or not 1 <= len(items) <= 24:
                return None
            for item in items:
                if not isinstance(item, dict) or str(item.get("shape", "")).lower() not in SKETCH_SHAPES:
                    return None
                part = _build_drawing_command(item, 0)
                if part is None or not _fits_sketch(part):
                    return None
                parts.append(part)
        board_side = "left" if command_dictionary.get("side") == "left" else "right"
        return DrawingCommand(parts=tuple(parts), board_side=board_side, **common_fields)

    if shape == "work":
        text = command_dictionary.get("text")
        if not isinstance(text, str):
            return None
        text = " ".join(text.split())
        # Never truncate an equation into a different statement.
        if not text or len(text) > MAXIMUM_WORK_LENGTH:
            return None
        board_side = "left" if command_dictionary.get("side") == "left" else "right"
        return DrawingCommand(text=text, board_side=board_side, **common_fields)

    if shape in STROKE_SHAPES:
        points = _read_points(command_dictionary.get("points"))
        if len(points) < 2:
            logger.info("Skipping a %s with fewer than two points", shape)
            return None
        return DrawingCommand(points=points, **common_fields)

    if shape in BOX_SHAPES:
        box = _read_box(command_dictionary.get("box"))
        if box is None:
            logger.info("Skipping a %s without a valid box", shape)
            return None
        return DrawingCommand(box=box, **common_fields)

    # label
    anchor = _read_point(command_dictionary.get("at"))
    label_text = str(command_dictionary.get("text", "")).strip()[:MAXIMUM_LABEL_LENGTH]
    if anchor is None or not label_text:
        logger.info("Skipping a label without a position or text")
        return None
    return DrawingCommand(anchor=anchor, text=label_text, **common_fields)


def _fits_sketch(part: DrawingCommand) -> bool:
    points = part.points
    if part.anchor:
        points = (part.anchor,)
    elif part.box:
        points = (part.box[:2], part.box[2:])
    return all(0 <= horizontal <= 600 and 0 <= vertical <= 240 for horizontal, vertical in points)


def _read_point(raw_value) -> Point | None:
    if isinstance(raw_value, (list, tuple)) and len(raw_value) == 2:
        try:
            point = (float(raw_value[0]), float(raw_value[1]))
            return point if all(math.isfinite(value) for value in point) else None
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def _read_points(raw_value) -> tuple[Point, ...]:
    if not isinstance(raw_value, (list, tuple)) or len(raw_value) > 128:
        return ()
    points = [_read_point(raw_point) for raw_point in raw_value]
    return tuple(point for point in points if point is not None)


def _read_box(raw_value) -> tuple[float, float, float, float] | None:
    if not isinstance(raw_value, (list, tuple)) or len(raw_value) != 4:
        return None
    try:
        first_x, first_y, second_x, second_y = (float(value) for value in raw_value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(value) for value in (first_x, first_y, second_x, second_y)):
        return None
    left, right = sorted((first_x, second_x))
    top, bottom = sorted((first_y, second_y))
    if right - left < 2 or bottom - top < 2:
        return None
    return (left, top, right, bottom)


def _read_screen_number(raw_value) -> int | None:
    try:
        screen_number = int(raw_value)
    except (TypeError, ValueError, OverflowError):
        return None
    return screen_number if screen_number >= 1 else None
