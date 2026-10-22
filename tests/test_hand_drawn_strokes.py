import math
import random

from spooky.ui.hand_drawn_strokes import (
    arrowhead_strokes,
    distance_between,
    hand_drawn_loop,
    hand_drawn_path,
    resample_polyline,
    rounded_box_outline,
    smooth_curve_through,
    stroke_length,
)
from spooky.voice.elevenlabs_tts_client import SpeechTiming


def test_resampled_line_keeps_its_ends_and_length():
    resampled = resample_polyline([(0, 0), (100, 0)])
    assert resampled[0] == (0, 0) and resampled[-1] == (100, 0)
    assert math.isclose(stroke_length(resampled), 100)
    assert all(distance_between(first, second) <= 4.01 for first, second in zip(resampled, resampled[1:]))


def test_smooth_curve_passes_through_every_waypoint():
    waypoints = [(0, 0), (50, 40), (120, 10), (200, 60)]
    curve = smooth_curve_through(waypoints)
    for waypoint in waypoints:
        assert min(distance_between(waypoint, curve_point) for curve_point in curve) < 0.5


def test_wobble_stays_close_to_the_ideal_path_and_repeats_for_the_same_seed():
    first_drawing = hand_drawn_path([(0, 0), (300, 0)], is_curved=False, random_generator=random.Random(7))
    second_drawing = hand_drawn_path([(0, 0), (300, 0)], is_curved=False, random_generator=random.Random(7))
    assert first_drawing == second_drawing
    assert all(abs(point_y) <= 2.0 for _, point_y in first_drawing)
    assert any(abs(point_y) > 0.2 for _, point_y in first_drawing)


def test_loop_rings_its_box_snugly_and_overlaps_where_it_closes():
    loop = hand_drawn_loop((100, 100, 200, 160), random.Random(1))
    for loop_point_x, loop_point_y in loop:
        # Clear of the box's sides (outside the ellipse that fits inside it)...
        assert ((loop_point_x - 150) / 50) ** 2 + ((loop_point_y - 130) / 30) ** 2 > 1
        # ...but not looping far out around the neighbours.
        assert 70 < loop_point_x < 230 and 80 < loop_point_y < 180
    ellipse_circumference_estimate = math.pi * (100 + 60) / 2 * 1.15
    assert stroke_length(loop) > ellipse_circumference_estimate


def test_arrowhead_points_back_along_the_stroke():
    left_barb, right_barb = arrowhead_strokes(resample_polyline([(0, 0), (100, 0)]), head_length=16)
    for barb in (left_barb, right_barb):
        assert barb[0] == (100, 0)
        assert barb[-1][0] < 100
    assert left_barb[-1][1] * right_barb[-1][1] < 0


def test_rounded_outline_goes_all_the_way_round_inside_the_box():
    outline = rounded_box_outline((0, 0, 200, 100), corner_radius=8)
    assert outline[0] == outline[-1] == (8, 0)
    assert all(0 - 1e-9 <= x <= 200 + 1e-9 and 0 - 1e-9 <= y <= 100 + 1e-9 for x, y in outline)
    # Close to the rectangle's perimeter, a little less for the rounded corners.
    assert 2 * (200 + 100) - 4 * 8 * (2 - math.pi / 2) - 1 < stroke_length(outline) < 2 * (200 + 100)

def test_speech_timing_uses_character_timings_or_estimates():
    timed = SpeechTiming(playback_start_time=10.0, duration_seconds=2.0, text_length=4, character_start_seconds=(0.0, 0.3, 0.9, 1.5))
    assert timed.seconds_into_speech_for_character(2) == 0.9
    assert timed.seconds_into_speech_for_character(10) == 2.0
    assert timed.playback_end_time == 12.0
    estimated = SpeechTiming(playback_start_time=0.0, duration_seconds=4.0, text_length=100, character_start_seconds=())
    assert estimated.seconds_into_speech_for_character(50) == 2.0
