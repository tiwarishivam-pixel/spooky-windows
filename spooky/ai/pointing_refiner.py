"""
Turns Claude's rough [POINT] guess into an exact spot on the real control.

Claude picks the coordinate from a screenshot shrunk to 1280 px, so on a
1920 px screen every screenshot pixel covers one and a half real ones, and
small icons are only a handful of pixels wide. Its guess usually lands near
the right control, sometimes on its neighbour (it can mistake one taskbar icon
for the next). Four steps fix that:

  1. Ask Windows UI Automation what control is under the guess. If its name
     matches the label Claude gave ("clock", "save button"), use the exact
     centre of that control. Free and instant.
  2. Otherwise look through every clickable control of that window for one
     named like the label, and take the closest one near the guess. Windows
     knows the names, so this corrects "pointed at Claude, meant VS Code".
  3. Otherwise crop the full-resolution capture around the guess, enlarge it,
     and ask Claude to place the point again on this close-up. It sees the
     area about three times sharper than in the whole-screen image.
  4. If the refined point sits inside a small control (an icon or a toolbar
     button) that isn't named as something else, centre on that control.

Runs on a background thread while the reply is already being spoken.
"""

import logging
import math
import re
import threading
from dataclasses import dataclass

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRect, Qt

from spooky.ai.claude_vision_client import ClaudeVisionClient
from spooky.ai.companion_prompts import POINT_REFINEMENT_SYSTEM_PROMPT
from spooky.ai.point_tag_parser import parse_pointing_tag
from spooky.screen.screen_capture import ScreenCapture
from spooky.screen.ui_automation_lookup import (
    ControlUnderPoint,
    find_clickable_controls_in_window_at_physical_point,
    find_controls_at_physical_point,
)

logger = logging.getLogger(__name__)

# The close-up covers this much of the screen around the guess, in logical
# pixels. Claude's misses are usually well under 100 px, so this keeps the
# target inside the crop with room to spare.
ZOOM_CROP_LOGICAL_WIDTH = 420
ZOOM_CROP_LOGICAL_HEIGHT = 280
# The crop is enlarged until its long edge is this many pixels (at most 3x),
# which stays under the size where the API would shrink it again.
ZOOM_IMAGE_LONG_EDGE_IN_PIXELS = 1260
MAXIMUM_ZOOM_FACTOR = 3.0
ZOOM_IMAGE_JPEG_QUALITY = 90

# A control counts as a real target only if it is smaller than this share of
# the screen; anything bigger is a pane, a page or a whole window.
MAXIMUM_CONTROL_SHARE_OF_SCREEN_WIDTH = 0.45
MAXIMUM_CONTROL_SHARE_OF_SCREEN_HEIGHT = 0.35
# Icons and toolbar buttons up to this size (logical pixels) get centred on,
# even without a matching name, once the zoomed look has landed inside them.
SMALL_CONTROL_MAXIMUM_LOGICAL_SIZE = 96
# How far from Claude's guess (logical pixels) a control named like its label
# may be and still count as the one it meant: a few taskbar icons or toolbar
# buttons over, not the other side of the screen.
NEARBY_SEARCH_MAXIMUM_LOGICAL_DISTANCE = 300

# Words in Claude's label that carry no meaning for matching ("the", "icon").
FILLER_LABEL_WORDS = {
    "a", "an", "the", "of", "on", "in", "to", "for", "and", "this", "that",
    "icon", "area", "option", "section", "window", "app", "entry",
}
# Words that say what kind of control it is. They must agree with the control's
# name or its type, so "new tab" can't snap to a "New chat" button. Each maps to
# fragments of UI Automation's localized control type names.
KIND_LABEL_WORDS = {
    "button": ("button",),
    "tab": ("tab",),
    "menu": ("menu",),
    "item": ("item",),
    "link": ("link",),
    "bar": ("bar", "edit", "combo box"),
    "field": ("edit", "combo box"),
    "box": ("box", "edit"),
    "panel": ("pane", "group"),
    "toolbar": ("tool bar",),
}


@dataclass(frozen=True)
class RefinedPointingTarget:
    position: QPointF
    # How the final spot was found, for the log: "ui automation", "zoom",
    # "zoom + ui automation", or "rough guess".
    method: str
    # The real control pointed at, when UI Automation found it: walkthroughs
    # check the user's click against its exact edges.
    control: ControlUnderPoint | None = None


# MARK: - Decisions (plain functions, unit-tested)


def split_into_words(text: str) -> list[str]:
    return [word for word in re.split(r"[^0-9a-z]+", text.lower()) if word]


def words_match(first_word: str, second_word: str) -> bool:
    if first_word == second_word:
        return True
    # "setting" vs "settings", "download" vs "downloads".
    shorter_word, longer_word = sorted((first_word, second_word), key=len)
    return len(shorter_word) >= 4 and longer_word.startswith(shorter_word)


def word_is_abbreviation_in_name(label_word: str, control_name_words: list[str]) -> bool:
    """
    True for "vs" or "vscode" against "Visual Studio Code": the initials of
    words next to each other in the name, optionally followed by the next word.
    """
    if not label_word.isalpha():
        return False
    for start_index in range(len(control_name_words)):
        for initial_count in range(2, 5):
            abbreviated_words = control_name_words[start_index : start_index + initial_count]
            # Each initial must come from a real word, not a number like "1".
            if len(abbreviated_words) < initial_count or not all(word.isalpha() for word in abbreviated_words):
                break
            initials = "".join(word[0] for word in abbreviated_words)
            if label_word == initials:
                return True
            following_word = control_name_words[start_index + initial_count : start_index + initial_count + 1]
            if following_word and label_word == initials + following_word[0]:
                return True
    return False


def label_matches_control(element_label: str | None, control: ControlUnderPoint) -> bool:
    """True when the control is plausibly the thing Claude named in its label."""
    if not element_label or not control.name:
        return False
    label_words = [word for word in split_into_words(element_label) if word not in FILLER_LABEL_WORDS]
    kind_words = [word for word in label_words if word in KIND_LABEL_WORDS]
    distinctive_words = [word for word in label_words if word not in KIND_LABEL_WORDS] or kind_words
    if not distinctive_words:
        return False
    control_name_words = split_into_words(control.name)

    matched_distinctive_word_count = sum(
        1
        for label_word in distinctive_words
        if any(words_match(label_word, control_name_word) for control_name_word in control_name_words)
        or word_is_abbreviation_in_name(label_word, control_name_words)
    )
    # More than half, so "new chat" doesn't match "New tab" on "new" alone.
    if matched_distinctive_word_count * 2 <= len(distinctive_words):
        return False

    control_type = control.control_type.lower()
    for kind_word in kind_words:
        kind_word_in_name = any(words_match(kind_word, control_name_word) for control_name_word in control_name_words)
        kind_word_fits_type = any(fragment in control_type for fragment in KIND_LABEL_WORDS[kind_word])
        if not (kind_word_in_name or kind_word_fits_type):
            return False
    return True


def is_control_sized(control: ControlUnderPoint, screen_physical_width: float, screen_physical_height: float) -> bool:
    return (
        4 <= control.width <= screen_physical_width * MAXIMUM_CONTROL_SHARE_OF_SCREEN_WIDTH
        and 4 <= control.height <= screen_physical_height * MAXIMUM_CONTROL_SHARE_OF_SCREEN_HEIGHT
    )


def find_control_named_like_label(
    controls: list[ControlUnderPoint],
    element_label: str | None,
    screen_physical_width: float,
    screen_physical_height: float,
) -> ControlUnderPoint | None:
    for control in controls:
        if is_control_sized(control, screen_physical_width, screen_physical_height) and label_matches_control(
            element_label, control
        ):
            return control
    return None


def find_small_control_containing_point(
    controls: list[ControlUnderPoint],
    physical_x: float,
    physical_y: float,
    device_pixel_ratio: float,
    element_label: str | None,
) -> ControlUnderPoint | None:
    """
    An icon-sized control the point is inside, to centre on. A control whose
    name says it is something else (Claude said "vs code", Windows says
    "Claude") is never used: centring on it would make the wrong spot look sure.
    """
    maximum_physical_size = SMALL_CONTROL_MAXIMUM_LOGICAL_SIZE * device_pixel_ratio
    for control in controls:
        name_disagrees_with_label = (
            bool(element_label) and bool(control.name) and not label_matches_control(element_label, control)
        )
        if (
            control.contains(physical_x, physical_y)
            and 4 <= control.width <= maximum_physical_size
            and 4 <= control.height <= maximum_physical_size
            and not name_disagrees_with_label
        ):
            return control
    return None


def find_nearest_control_named_like_label(
    controls: list[ControlUnderPoint],
    element_label: str | None,
    physical_x: float,
    physical_y: float,
    maximum_physical_distance: float,
    screen_physical_width: float,
    screen_physical_height: float,
) -> ControlUnderPoint | None:
    """
    Among all controls of the window, the one named like the label that is
    closest to Claude's guess, if it is close enough to be the one it meant.
    Distance is measured to the control's edge, so 0 when the guess is inside it.
    """
    nearest_control = None
    nearest_distance = math.inf
    for control in controls:
        if not (
            is_control_sized(control, screen_physical_width, screen_physical_height)
            and label_matches_control(element_label, control)
        ):
            continue
        horizontal_gap = max(control.left - physical_x, 0.0, physical_x - control.right)
        vertical_gap = max(control.top - physical_y, 0.0, physical_y - control.bottom)
        distance_to_control = math.hypot(horizontal_gap, vertical_gap)
        if distance_to_control < nearest_distance:
            nearest_control, nearest_distance = control, distance_to_control
    if nearest_distance <= maximum_physical_distance:
        return nearest_control
    return None


def compute_crop_rectangle(
    center_x: float, center_y: float, crop_width: int, crop_height: int, image_width: int, image_height: int
) -> tuple[int, int, int, int]:
    """
    A crop_width x crop_height box centred on the point, slid back inside the
    image when the point is near an edge (never shrunk, unless the image itself
    is smaller). Returns left, top, width, height in image pixels.
    """
    crop_width = min(crop_width, image_width)
    crop_height = min(crop_height, image_height)
    left = round(center_x - crop_width / 2)
    top = round(center_y - crop_height / 2)
    left = max(0, min(left, image_width - crop_width))
    top = max(0, min(top, image_height - crop_height))
    return left, top, crop_width, crop_height


# MARK: - Refinement


def refine_pointing_target(
    screen_capture: ScreenCapture,
    rough_position: QPointF,
    element_label: str | None,
    spoken_text: str,
    claude_vision_client: ClaudeVisionClient,
    cancellation_event: threading.Event,
) -> RefinedPointingTarget:
    """Returns the best spot to point at. Never raises: on any failure it keeps the rough guess."""
    try:
        return _refine_pointing_target(
            screen_capture, rough_position, element_label, spoken_text, claude_vision_client, cancellation_event
        )
    except Exception:
        logger.exception("Pointing refinement failed; using Claude's first guess")
        return RefinedPointingTarget(position=rough_position, method="rough guess")


def _refine_pointing_target(
    screen_capture: ScreenCapture,
    rough_position: QPointF,
    element_label: str | None,
    spoken_text: str,
    claude_vision_client: ClaudeVisionClient,
    cancellation_event: threading.Event,
) -> RefinedPointingTarget:
    screen_physical_width = screen_capture.full_resolution_image.width()
    screen_physical_height = screen_capture.full_resolution_image.height()

    rough_physical_x, rough_physical_y = screen_capture.logical_to_physical(rough_position)
    controls_at_rough_guess = find_controls_at_physical_point(round(rough_physical_x), round(rough_physical_y))
    named_control = find_control_named_like_label(
        controls_at_rough_guess, element_label, screen_physical_width, screen_physical_height
    )
    if named_control is not None:
        return _point_at_control_center(screen_capture, named_control, "ui automation", rough_position)

    if cancellation_event.is_set():
        return RefinedPointingTarget(position=rough_position, method="rough guess")

    # The guess can land on the neighbour of the right control (one taskbar icon
    # over). Windows knows every control's name, so look for the one Claude named
    # among all controls of that window and take the closest.
    if element_label:
        nearby_named_control = find_nearest_control_named_like_label(
            find_clickable_controls_in_window_at_physical_point(round(rough_physical_x), round(rough_physical_y)),
            element_label,
            rough_physical_x,
            rough_physical_y,
            NEARBY_SEARCH_MAXIMUM_LOGICAL_DISTANCE * screen_capture.device_pixel_ratio,
            screen_physical_width,
            screen_physical_height,
        )
        if nearby_named_control is not None:
            return _point_at_control_center(
                screen_capture, nearby_named_control, "ui automation search", rough_position
            )

    if cancellation_event.is_set():
        return RefinedPointingTarget(position=rough_position, method="rough guess")

    zoomed_position = _ask_claude_on_zoomed_crop(
        screen_capture, rough_position, element_label, spoken_text, claude_vision_client
    )
    if zoomed_position is None:
        return RefinedPointingTarget(position=rough_position, method="rough guess")

    zoomed_physical_x, zoomed_physical_y = screen_capture.logical_to_physical(zoomed_position)
    controls_at_zoomed_point = find_controls_at_physical_point(round(zoomed_physical_x), round(zoomed_physical_y))
    control_to_center_on = find_control_named_like_label(
        controls_at_zoomed_point, element_label, screen_physical_width, screen_physical_height
    ) or find_small_control_containing_point(
        controls_at_zoomed_point,
        zoomed_physical_x,
        zoomed_physical_y,
        screen_capture.device_pixel_ratio,
        element_label,
    )
    if control_to_center_on is not None:
        return _point_at_control_center(screen_capture, control_to_center_on, "zoom + ui automation", rough_position)

    _log_refinement("zoom", rough_position, zoomed_position)
    return RefinedPointingTarget(position=zoomed_position, method="zoom")


def _point_at_control_center(
    screen_capture: ScreenCapture, control: ControlUnderPoint, method: str, rough_position: QPointF
) -> RefinedPointingTarget:
    center_physical_x, center_physical_y = control.center
    control_center = screen_capture.physical_to_logical(center_physical_x, center_physical_y)
    _log_refinement(f"{method} ({control.control_type} {control.name[:40]!r})", rough_position, control_center)
    return RefinedPointingTarget(position=control_center, method=method, control=control)


def _log_refinement(method_description: str, rough_position: QPointF, final_position: QPointF) -> None:
    logger.info(
        "Pointing refined by %s: (%d, %d) -> (%d, %d), moved %.0f px",
        method_description,
        rough_position.x(),
        rough_position.y(),
        final_position.x(),
        final_position.y(),
        math.hypot(final_position.x() - rough_position.x(), final_position.y() - rough_position.y()),
    )


def _ask_claude_on_zoomed_crop(
    screen_capture: ScreenCapture,
    rough_position: QPointF,
    element_label: str | None,
    spoken_text: str,
    claude_vision_client: ClaudeVisionClient,
) -> QPointF | None:
    full_resolution_image = screen_capture.full_resolution_image
    device_pixel_ratio = screen_capture.device_pixel_ratio
    screen_origin = screen_capture.screen_geometry.topLeft()

    # The capture's pixel (0, 0) is the screen's top-left corner.
    rough_x_in_image = (rough_position.x() - screen_origin.x()) * device_pixel_ratio
    rough_y_in_image = (rough_position.y() - screen_origin.y()) * device_pixel_ratio
    crop_left, crop_top, crop_width, crop_height = compute_crop_rectangle(
        rough_x_in_image,
        rough_y_in_image,
        round(ZOOM_CROP_LOGICAL_WIDTH * device_pixel_ratio),
        round(ZOOM_CROP_LOGICAL_HEIGHT * device_pixel_ratio),
        full_resolution_image.width(),
        full_resolution_image.height(),
    )
    zoom_factor = min(MAXIMUM_ZOOM_FACTOR, max(1.0, ZOOM_IMAGE_LONG_EDGE_IN_PIXELS / max(crop_width, crop_height)))
    zoomed_crop_image = full_resolution_image.copy(QRect(crop_left, crop_top, crop_width, crop_height)).scaled(
        round(crop_width * zoom_factor),
        round(crop_height * zoom_factor),
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )

    jpeg_byte_array = QByteArray()
    jpeg_buffer = QBuffer(jpeg_byte_array)
    jpeg_buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    zoomed_crop_image.save(jpeg_buffer, "JPEG", ZOOM_IMAGE_JPEG_QUALITY)
    jpeg_buffer.close()

    zoomed_image_width = zoomed_crop_image.width()
    zoomed_image_height = zoomed_crop_image.height()
    reply_text = claude_vision_client.locate_element_in_image(
        image_bytes=bytes(jpeg_byte_array.data()),
        system_prompt=POINT_REFINEMENT_SYSTEM_PROMPT,
        user_prompt=(
            f"element: {element_label or 'the thing described below'}\n"
            f"what was said about it: {spoken_text}\n"
            f"this image is {zoomed_image_width}x{zoomed_image_height} pixels."
        ),
    )
    parse_result = parse_pointing_tag(reply_text.strip())
    if parse_result.coordinate_in_screenshot_pixels is None:
        logger.info("Zoomed look found no %r near the first guess (reply: %r)", element_label, reply_text[:80])
        return None

    x_in_zoomed_image, y_in_zoomed_image = parse_result.coordinate_in_screenshot_pixels
    if not (0 <= x_in_zoomed_image <= zoomed_image_width and 0 <= y_in_zoomed_image <= zoomed_image_height):
        logger.info("Zoomed look answered outside the image: %r", reply_text[:80])
        return None

    x_in_full_image = crop_left + x_in_zoomed_image / zoom_factor
    y_in_full_image = crop_top + y_in_zoomed_image / zoom_factor
    return QPointF(
        screen_origin.x() + x_in_full_image / device_pixel_ratio,
        screen_origin.y() + y_in_full_image / device_pixel_ratio,
    )
