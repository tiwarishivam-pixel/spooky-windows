"""
Geometry that makes Spooky's drawings look drawn by hand rather than by a
ruler: strokes wobble a little, rings overshoot where they close, and curves flow smoothly through the points Claude gave.

Everything here is plain math on (x, y) tuples in logical pixels, with no Qt,
so it can be unit-tested. A "stroke" is a list of points drawn as one pen
movement; a drawing is a list of strokes drawn one after another.

The randomness is seeded per drawing, so a stroke keeps the same wobble every
frame instead of shimmering while it animates.
"""

import math
import random

Point = tuple[float, float]
Stroke = list[Point]

# Points are spaced this far apart along a stroke, so the wobble and the
# draw-on animation are smooth.
POINT_SPACING_IN_PIXELS = 4.0
# How far a stroke drifts sideways from its ideal path.
WOBBLE_AMPLITUDE_IN_PIXELS = 1.3
# A loop is drawn a bit past a full turn, the way a pen closes a circle.
LOOP_OVERSHOOT_FRACTION = 0.08
# Rings sit a little outside the thing they circle, so they don't cover it,
# but snugly, so they don't swallow the symbols next to it.
LOOP_PADDING_IN_PIXELS = 4.0
LOOP_SIZE_FACTOR = 1.15
ARROWHEAD_LENGTH_IN_PIXELS = 16.0
ARROWHEAD_SPREAD_DEGREES = 28.0


def distance_between(first_point: Point, second_point: Point) -> float:
    return math.hypot(second_point[0] - first_point[0], second_point[1] - first_point[1])


def stroke_length(stroke: Stroke) -> float:
    return sum(distance_between(stroke[index], stroke[index + 1]) for index in range(len(stroke) - 1))


def resample_polyline(points: list[Point], spacing: float = POINT_SPACING_IN_PIXELS) -> Stroke:
    """The same straight-segment path, with a point every `spacing` pixels."""
    if len(points) < 2:
        return list(points)
    resampled_points: Stroke = [points[0]]
    for segment_start, segment_end in zip(points, points[1:]):
        segment_length = distance_between(segment_start, segment_end)
        step_count = max(1, math.ceil(segment_length / spacing))
        for step_index in range(1, step_count + 1):
            progress = step_index / step_count
            resampled_points.append(
                (
                    segment_start[0] + (segment_end[0] - segment_start[0]) * progress,
                    segment_start[1] + (segment_end[1] - segment_start[1]) * progress,
                )
            )
    return resampled_points


def smooth_curve_through(points: list[Point], spacing: float = POINT_SPACING_IN_PIXELS) -> Stroke:
    """
    A Catmull-Rom curve that passes through every point in order: Claude gives
    a few waypoints (a route on a map, the outline of a shape) and the pen
    flows through them instead of turning sharp corners.
    """
    if len(points) < 3:
        return resample_polyline(points, spacing)
    padded_points = [points[0], *points, points[-1]]
    curve_points: Stroke = [points[0]]
    for segment_index in range(1, len(padded_points) - 2):
        before_point, start_point, end_point, after_point = padded_points[segment_index - 1 : segment_index + 3]
        step_count = max(2, math.ceil(distance_between(start_point, end_point) / spacing))
        for step_index in range(1, step_count + 1):
            progress = step_index / step_count
            progress_squared = progress * progress
            progress_cubed = progress_squared * progress
            curve_points.append(
                tuple(
                    0.5
                    * (
                        2 * start_point[axis]
                        + (end_point[axis] - before_point[axis]) * progress
                        + (2 * before_point[axis] - 5 * start_point[axis] + 4 * end_point[axis] - after_point[axis])
                        * progress_squared
                        + (3 * start_point[axis] - before_point[axis] - 3 * end_point[axis] + after_point[axis])
                        * progress_cubed
                    )
                    for axis in (0, 1)
                )
            )
    return curve_points


def add_hand_wobble(stroke: Stroke, random_generator: random.Random, amplitude: float = WOBBLE_AMPLITUDE_IN_PIXELS) -> Stroke:
    """Nudges each point sideways along a slow, smooth wave, like an unsteady hand."""
    if len(stroke) < 3:
        return list(stroke)
    first_wave_phase = random_generator.uniform(0, math.tau)
    second_wave_phase = random_generator.uniform(0, math.tau)
    first_wave_length = random_generator.uniform(60, 140)
    second_wave_length = random_generator.uniform(25, 50)

    wobbly_stroke: Stroke = []
    distance_along_stroke = 0.0
    for point_index, point in enumerate(stroke):
        if point_index > 0:
            distance_along_stroke += distance_between(stroke[point_index - 1], point)
        previous_point = stroke[max(0, point_index - 1)]
        next_point = stroke[min(len(stroke) - 1, point_index + 1)]
        direction_x, direction_y = next_point[0] - previous_point[0], next_point[1] - previous_point[1]
        direction_length = math.hypot(direction_x, direction_y) or 1.0
        # Perpendicular to the direction of travel.
        normal_x, normal_y = -direction_y / direction_length, direction_x / direction_length
        sideways_offset = amplitude * (
            0.7 * math.sin(first_wave_phase + math.tau * distance_along_stroke / first_wave_length)
            + 0.3 * math.sin(second_wave_phase + math.tau * distance_along_stroke / second_wave_length)
        )
        wobbly_stroke.append((point[0] + normal_x * sideways_offset, point[1] + normal_y * sideways_offset))
    return wobbly_stroke


def hand_drawn_path(points: list[Point], is_curved: bool, random_generator: random.Random) -> Stroke:
    path_through_points = smooth_curve_through(points) if is_curved else resample_polyline(points)
    return add_hand_wobble(path_through_points, random_generator)


def hand_drawn_loop(box: tuple[float, float, float, float], random_generator: random.Random) -> Stroke:
    """A snug ring around the box, starting top-left and closing a little past its start."""
    left, top, right, bottom = box
    center_x, center_y = (left + right) / 2, (top + bottom) / 2
    # An ellipse through the box corners would be sqrt(2) times the half-sizes,
    # far too loose around a word or a symbol. Text rarely fills a box's
    # corners, so the ring clears the sides and lets the corners graze it.
    radius_x = (right - left) / 2 * LOOP_SIZE_FACTOR + LOOP_PADDING_IN_PIXELS
    radius_y = (bottom - top) / 2 * LOOP_SIZE_FACTOR + LOOP_PADDING_IN_PIXELS
    start_angle = math.radians(random_generator.uniform(200, 240))
    sweep_angle = math.tau * (1 + LOOP_OVERSHOOT_FRACTION)
    circumference = math.pi * (3 * (radius_x + radius_y) - math.sqrt((3 * radius_x + radius_y) * (radius_x + 3 * radius_y)))
    point_count = max(24, math.ceil(circumference * (1 + LOOP_OVERSHOOT_FRACTION) / POINT_SPACING_IN_PIXELS))
    # The pen drifts in or out slightly as it goes round, so the overlap doesn't sit exactly on the start.
    radius_drift = random_generator.uniform(-0.03, 0.03)
    loop_points: Stroke = []
    for point_index in range(point_count + 1):
        progress = point_index / point_count
        angle = start_angle + sweep_angle * progress
        radius_scale = 1 + radius_drift * progress
        loop_points.append(
            (center_x + radius_x * radius_scale * math.cos(angle), center_y + radius_y * radius_scale * math.sin(angle))
        )
    return add_hand_wobble(loop_points, random_generator)


def rounded_box_outline(box: tuple[float, float, float, float], corner_radius: float) -> Stroke:
    """
    The outline of a rounded rectangle as one stroke, clockwise from the top-left,
    for boxes and the dashed frames of regions. Kept exact (no wobble), like
    HeyClicky's boxes; wobble would also make dashes look broken.
    """
    left, top, right, bottom = box
    corner_radius = max(0.0, min(corner_radius, (right - left) / 2, (bottom - top) / 2))
    corner_steps = 6
    outline_points: list[Point] = []
    # Corner centres in clockwise order, each with the angle its arc starts at.
    corners = [
        (right - corner_radius, top + corner_radius, -math.pi / 2),
        (right - corner_radius, bottom - corner_radius, 0.0),
        (left + corner_radius, bottom - corner_radius, math.pi / 2),
        (left + corner_radius, top + corner_radius, math.pi),
    ]
    outline_points.append((left + corner_radius, top))
    for corner_center_x, corner_center_y, start_angle in corners:
        for step_index in range(corner_steps + 1):
            angle = start_angle + (math.pi / 2) * step_index / corner_steps
            outline_points.append(
                (corner_center_x + corner_radius * math.cos(angle), corner_center_y + corner_radius * math.sin(angle))
            )
    outline_points.append((left + corner_radius, top))
    return resample_polyline(outline_points)


def arrowhead_strokes(stroke: Stroke, head_length: float = ARROWHEAD_LENGTH_IN_PIXELS) -> list[Stroke]:
    """Two short lines back from the stroke's end, along the direction it was travelling."""
    tip = stroke[-1]
    # Look back a little way so a tiny wobble at the very end doesn't skew the head.
    reference_point = stroke[0]
    distance_walked = 0.0
    for point_index in range(len(stroke) - 1, 0, -1):
        distance_walked += distance_between(stroke[point_index], stroke[point_index - 1])
        if distance_walked >= head_length:
            reference_point = stroke[point_index - 1]
            break
    direction_angle = math.atan2(tip[1] - reference_point[1], tip[0] - reference_point[0])
    head_strokes: list[Stroke] = []
    for side in (-1, 1):
        barb_angle = direction_angle + math.pi + side * math.radians(ARROWHEAD_SPREAD_DEGREES)
        barb_end = (tip[0] + head_length * math.cos(barb_angle), tip[1] + head_length * math.sin(barb_angle))
        head_strokes.append(resample_polyline([tip, barb_end]))
    return head_strokes
