"""
Parses the [POINT:...] tag Claude appends to its replies, and maps the
coordinate from screenshot pixel space onto the real screen.

Port of CompanionManager.parsePointingCoordinates (Swift). Kept free of Qt so
it can be unit-tested without a display.
"""

import re
from dataclasses import dataclass

# Matches [POINT:none] or [POINT:123,456:label] or [POINT:123,456:label:screen2],
# only when the tag sits at the very end of the reply.
POINT_TAG_PATTERN = re.compile(
    r"\[POINT:(?:none|(\d+)\s*,\s*(\d+)(?::([^\]:\s][^\]:]*?))?(?::screen(\d+))?)\]\s*$"
)


@dataclass(frozen=True)
class PointingParseResult:
    # The reply with the [POINT:...] tag removed. This is what gets spoken.
    spoken_text: str
    # Pixel coordinate in the screenshot's space, or None for [POINT:none] / no tag.
    coordinate_in_screenshot_pixels: tuple[float, float] | None
    # Short label such as "save button", "none", or None when there was no tag.
    element_label: str | None
    # 1-based screen number from the tag, or None to mean "the cursor's screen".
    screen_number: int | None


def parse_pointing_tag(response_text: str) -> PointingParseResult:
    match = POINT_TAG_PATTERN.search(response_text)
    if match is None:
        return PointingParseResult(
            spoken_text=response_text,
            coordinate_in_screenshot_pixels=None,
            element_label=None,
            screen_number=None,
        )

    spoken_text = response_text[: match.start()].strip()

    x_text, y_text, label_text, screen_text = match.groups()
    if x_text is None or y_text is None:
        return PointingParseResult(
            spoken_text=spoken_text,
            coordinate_in_screenshot_pixels=None,
            element_label="none",
            screen_number=None,
        )

    return PointingParseResult(
        spoken_text=spoken_text,
        coordinate_in_screenshot_pixels=(float(x_text), float(y_text)),
        element_label=label_text.strip() if label_text else None,
        screen_number=int(screen_text) if screen_text else None,
    )


def map_screenshot_point_to_screen_point(
    coordinate_in_screenshot_pixels: tuple[float, float],
    screenshot_width_in_pixels: int,
    screenshot_height_in_pixels: int,
    screen_geometry_left: int,
    screen_geometry_top: int,
    screen_geometry_width: int,
    screen_geometry_height: int,
) -> tuple[float, float]:
    """
    Scales a point from the downsized screenshot (top-left origin) to Qt's
    global logical screen coordinates (also top-left origin on Windows, so
    unlike the macOS version there is no Y flip).
    """
    screenshot_x, screenshot_y = coordinate_in_screenshot_pixels

    clamped_screenshot_x = max(0.0, min(screenshot_x, float(screenshot_width_in_pixels)))
    clamped_screenshot_y = max(0.0, min(screenshot_y, float(screenshot_height_in_pixels)))

    screen_local_x = clamped_screenshot_x * (screen_geometry_width / screenshot_width_in_pixels)
    screen_local_y = clamped_screenshot_y * (screen_geometry_height / screenshot_height_in_pixels)

    return (screen_local_x + screen_geometry_left, screen_local_y + screen_geometry_top)
