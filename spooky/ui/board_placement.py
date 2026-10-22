"""
Decides where Spooky's glass board goes: somewhere empty on the screen,
beside the thing being explained, never on top of it.

Every candidate spot gets a score from three things:
  - how much of the content being explained it would cover (the drawings on
    the screen and the area the answer is about): covering it is the worst;
  - how busy the screen is underneath (lots of edges = text and pictures),
    measured from the screenshot;
  - how far it is from the thing being explained, so the eye doesn't have to
    travel across the whole screen.
The lowest score wins. Plain numpy, so it can be unit-tested.
"""

import math

import numpy

Box = tuple[float, float, float, float]  # left, top, right, bottom
Rectangle = tuple[float, float, float, float]  # left, top, width, height

COVERING_CONTENT_WEIGHT = 4.0
BUSY_BACKGROUND_WEIGHT = 1.0
DISTANCE_WEIGHT = 0.35
# Candidate spots are tried on a grid this fine (share of the screen size).
CANDIDATE_STEP_SHARE = 0.03
EDGE_MARGIN_IN_PIXELS = 16


def busyness_map_from_grey(grey_values: numpy.ndarray) -> numpy.ndarray:
    """0 (flat, empty) to 1 (busy) per pixel of a small grey screenshot, from how strong its edges are."""
    values = grey_values.astype(numpy.float32)
    vertical_change, horizontal_change = numpy.gradient(values)
    edge_strength = numpy.hypot(vertical_change, horizontal_change)
    # Anything past a clear text edge counts as fully busy.
    return numpy.clip(edge_strength / 40.0, 0.0, 1.0)


def choose_board_rectangle(
    screen_area: Rectangle,
    board_width: float,
    board_height: float,
    subject_boxes: list[Box],
    busyness_map: numpy.ndarray | None,
) -> Rectangle:
    """
    The best spot for the board inside `screen_area` (the screen minus the
    taskbar, in logical pixels). `busyness_map` covers the same area.
    """
    area_left, area_top, area_width, area_height = screen_area
    board_width = min(board_width, area_width - 2 * EDGE_MARGIN_IN_PIXELS)
    board_height = min(board_height, area_height - 2 * EDGE_MARGIN_IN_PIXELS)
    subject_center = _center_of_boxes(subject_boxes) or (area_left + area_width / 2, area_top + area_height / 2)
    screen_diagonal = math.hypot(area_width, area_height)
    summed_busyness = _summed_area_table(busyness_map) if busyness_map is not None else None

    best_rectangle: Rectangle = (
        area_left + area_width - board_width - EDGE_MARGIN_IN_PIXELS,
        area_top + EDGE_MARGIN_IN_PIXELS,
        board_width,
        board_height,
    )
    best_score = math.inf
    step_x = max(8.0, area_width * CANDIDATE_STEP_SHARE)
    step_y = max(8.0, area_height * CANDIDATE_STEP_SHARE)
    candidate_left = area_left + EDGE_MARGIN_IN_PIXELS
    while candidate_left + board_width <= area_left + area_width - EDGE_MARGIN_IN_PIXELS:
        candidate_top = area_top + EDGE_MARGIN_IN_PIXELS
        while candidate_top + board_height <= area_top + area_height - EDGE_MARGIN_IN_PIXELS:
            candidate_box = (candidate_left, candidate_top, candidate_left + board_width, candidate_top + board_height)
            covered_share = sum(_overlap_area(candidate_box, subject_box) for subject_box in subject_boxes) / (
                board_width * board_height
            )
            busy_share = (
                _mean_busyness(summed_busyness, busyness_map.shape, screen_area, candidate_box)
                if summed_busyness is not None
                else 0.0
            )
            candidate_center = (candidate_left + board_width / 2, candidate_top + board_height / 2)
            distance_share = math.hypot(
                candidate_center[0] - subject_center[0], candidate_center[1] - subject_center[1]
            ) / screen_diagonal
            score = (
                COVERING_CONTENT_WEIGHT * covered_share
                + BUSY_BACKGROUND_WEIGHT * busy_share
                + DISTANCE_WEIGHT * distance_share
            )
            if score < best_score:
                best_score = score
                best_rectangle = (candidate_left, candidate_top, board_width, board_height)
            candidate_top += step_y
        candidate_left += step_x
    return best_rectangle


def _center_of_boxes(boxes: list[Box]) -> tuple[float, float] | None:
    if not boxes:
        return None
    return (
        sum((box[0] + box[2]) / 2 for box in boxes) / len(boxes),
        sum((box[1] + box[3]) / 2 for box in boxes) / len(boxes),
    )


def _overlap_area(first_box: Box, second_box: Box) -> float:
    overlap_width = min(first_box[2], second_box[2]) - max(first_box[0], second_box[0])
    overlap_height = min(first_box[3], second_box[3]) - max(first_box[1], second_box[1])
    return max(0.0, overlap_width) * max(0.0, overlap_height)


def _summed_area_table(values: numpy.ndarray) -> numpy.ndarray:
    """Running totals so the sum over any rectangle takes four lookups."""
    table = numpy.zeros((values.shape[0] + 1, values.shape[1] + 1), dtype=numpy.float64)
    table[1:, 1:] = values.cumsum(axis=0).cumsum(axis=1)
    return table


def _mean_busyness(summed_busyness: numpy.ndarray, map_shape: tuple[int, int], screen_area: Rectangle, box: Box) -> float:
    area_left, area_top, area_width, area_height = screen_area
    map_height, map_width = map_shape
    first_column = int(numpy.clip((box[0] - area_left) / area_width * map_width, 0, map_width))
    last_column = int(numpy.clip((box[2] - area_left) / area_width * map_width, 0, map_width))
    first_row = int(numpy.clip((box[1] - area_top) / area_height * map_height, 0, map_height))
    last_row = int(numpy.clip((box[3] - area_top) / area_height * map_height, 0, map_height))
    cell_count = (last_column - first_column) * (last_row - first_row)
    if cell_count <= 0:
        return 0.0
    total = (
        summed_busyness[last_row, last_column]
        - summed_busyness[first_row, last_column]
        - summed_busyness[last_row, first_column]
        + summed_busyness[first_row, first_column]
    )
    return float(total / cell_count)
