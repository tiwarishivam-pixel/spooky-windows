"""
Parses the <draw>{...}</draw> tags Claude puts in its spoken reply when it
explains something by drawing on the screen, like a teacher at a whiteboard.

Each tag sits right before the words it illustrates, so besides the drawing
itself we record where in the spoken text it appeared. The speech's character
timings then tell us the exact moment to start drawing it.

Kept free of Qt so it can be unit-tested without a display.
"""

import json
import logging
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# Also matches an unclosed tag at the very end, so a reply cut off mid-drawing
# never gets its JSON read out loud.
DRAW_TAG_PATTERN = re.compile(r"<draw>(.*?)(?:</draw>|\Z)", re.DOTALL)

SUPPORTED_SHAPES = {"line", "curve", "arrow", "ellipse", "rect", "highlight", "text", "clear"}
SUPPORTED_COLORS = {"red", "blue", "green", "yellow", "orange", "purple", "pink", "white", "black"}
SUPPORTED_STROKE_WIDTHS = {"thin", "normal", "thick"}
SUPPORTED_TEXT_SIZES = {"small", "medium", "large"}
MAXIMUM_TEXT_LENGTH = 80


@dataclass(frozen=True)
class DrawingCommand:
    shape: str
    # Coordinates are in the screenshot's pixel space, like [POINT] tags.
    # line / curve / arrow: the points the stroke passes through.
    points: tuple[tuple[float, float], ...] = ()
    # ellipse / rect / highlight: left, top, right, bottom.
    box: tuple[float, float, float, float] | None = None
    # text: where the note starts (its left edge, vertically centred).
    anchor: tuple[float, float] | None = None
    text: str = ""
    text_size: str = "medium"
    color: str = "red"
    stroke_width: str = "normal"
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
        _with_offset(command, min(command.speech_character_offset, len(spoken_text))) for command in drawing_commands
    ]
    return DrawingScriptParseResult(spoken_text=spoken_text, drawing_commands=clamped_commands)


def _append_spoken_text(spoken_text: str, text_segment: str) -> str:
    collapsed_segment = re.sub(r"\s+", " ", text_segment).strip()
    if not collapsed_segment:
        return spoken_text
    if not spoken_text:
        return collapsed_segment
    return f"{spoken_text} {collapsed_segment}"


def _with_offset(drawing_command: DrawingCommand, speech_character_offset: int) -> DrawingCommand:
    if drawing_command.speech_character_offset == speech_character_offset:
        return drawing_command
    return DrawingCommand(**{**drawing_command.__dict__, "speech_character_offset": speech_character_offset})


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


def _build_drawing_command(command_dictionary: dict, speech_character_offset: int) -> DrawingCommand | None:
    shape = str(command_dictionary.get("shape", "")).lower()
    if shape not in SUPPORTED_SHAPES:
        logger.info("Skipping a drawing with unknown shape %r", shape)
        return None

    color = str(command_dictionary.get("color", "red")).lower()
    stroke_width = str(command_dictionary.get("width", "normal")).lower()
    text_size = str(command_dictionary.get("size", "medium")).lower()
    common_fields = {
        "shape": shape,
        "color": color if color in SUPPORTED_COLORS else "red",
        "stroke_width": stroke_width if stroke_width in SUPPORTED_STROKE_WIDTHS else "normal",
        "text_size": text_size if text_size in SUPPORTED_TEXT_SIZES else "medium",
        "screen_number": _read_screen_number(command_dictionary.get("screen")),
        "speech_character_offset": speech_character_offset,
    }

    if shape == "clear":
        return DrawingCommand(**common_fields)

    if shape in ("line", "curve", "arrow"):
        points = _read_points(command_dictionary.get("points"))
        if len(points) < 2:
            logger.info("Skipping a %s with fewer than two points", shape)
            return None
        return DrawingCommand(points=points, **common_fields)

    if shape in ("ellipse", "rect", "highlight"):
        box = _read_box(command_dictionary.get("box"))
        if box is None:
            logger.info("Skipping a %s without a valid box", shape)
            return None
        return DrawingCommand(box=box, **common_fields)

    # text
    anchor = _read_point(command_dictionary.get("at"))
    note_text = str(command_dictionary.get("text", "")).strip()[:MAXIMUM_TEXT_LENGTH]
    if anchor is None or not note_text:
        logger.info("Skipping a text note without position or text")
        return None
    return DrawingCommand(anchor=anchor, text=note_text, **common_fields)


def _read_point(raw_value) -> tuple[float, float] | None:
    if isinstance(raw_value, (list, tuple)) and len(raw_value) == 2:
        try:
            return (float(raw_value[0]), float(raw_value[1]))
        except (TypeError, ValueError):
            return None
    return None


def _read_points(raw_value) -> tuple[tuple[float, float], ...]:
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


def _read_screen_number(raw_value) -> int | None:
    try:
        screen_number = int(raw_value)
    except (TypeError, ValueError):
        return None
    return screen_number if screen_number >= 1 else None
