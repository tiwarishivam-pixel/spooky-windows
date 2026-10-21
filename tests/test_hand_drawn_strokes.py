import math
import random

from spooky.ui.hand_drawn_strokes import (
    arrowhead_strokes,
    distance_between,
    hand_drawn_box,
    hand_drawn_loop,
    hand_drawn_path,
    resample_polyline,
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


def test_loop_surrounds_its_box_and_overlaps_where_it_closes():
    loop = hand_drawn_loop((100, 100, 200, 160), random.Random(1))
    for loop_point_x, loop_point_y in loop:
        is_inside_box = 100 < loop_point_x < 200 and 100 < loop_point_y < 160
        assert not is_inside_box
    ellipse_circumference_estimate = math.pi * (100 + 60) / 2 * 1.18
    assert stroke_length(loop) > ellipse_circumference_estimate


def test_box_corners_cross_like_a_pen_drawn_box():
    top_side, right_side, bottom_side, left_side = hand_drawn_box((0, 0, 100, 50), random.Random(3))
    assert top_side[0][0] < 0 and top_side[-1][0] > 100


def test_arrowhead_points_back_along_the_stroke():
    left_barb, right_barb = arrowhead_strokes(resample_polyline([(0, 0), (100, 0)]), head_length=16)
    for barb in (left_barb, right_barb):
        assert barb[0] == (100, 0)
        assert barb[-1][0] < 100
    assert left_barb[-1][1] * right_barb[-1][1] < 0


def test_speech_timing_uses_character_timings_or_estimates():
    timed = SpeechTiming(playback_start_time=10.0, duration_seconds=2.0, text_length=4, character_start_seconds=(0.0, 0.3, 0.9, 1.5))
    assert timed.seconds_into_speech_for_character(2) == 0.9
    assert timed.seconds_into_speech_for_character(10) == 2.0
    assert timed.playback_end_time == 12.0
    estimated = SpeechTiming(playback_start_time=0.0, duration_seconds=4.0, text_length=100, character_start_seconds=())
    assert estimated.seconds_into_speech_for_character(50) == 2.0
