import numpy

from spooky.ui.board_placement import busyness_map_from_grey, choose_board_rectangle

SCREEN_AREA = (0.0, 0.0, 1280.0, 672.0)


def boxes_overlap(first_box, second_box) -> bool:
    return not (
        first_box[2] <= second_box[0] or second_box[2] <= first_box[0] or first_box[3] <= second_box[1] or second_box[3] <= first_box[1]
    )


def as_box(rectangle):
    left, top, width, height = rectangle
    return (left, top, left + width, top + height)


def test_board_never_covers_the_thing_being_explained():
    equation_on_screen = (300.0, 580.0, 420.0, 640.0)
    board = choose_board_rectangle(SCREEN_AREA, 480, 330, [equation_on_screen], busyness_map=None)
    assert not boxes_overlap(as_box(board), equation_on_screen)


def test_board_prefers_the_empty_side_of_the_screen():
    # Left half full of text, right half blank.
    grey_screen = numpy.full((90, 160), 240, dtype=numpy.uint8)
    grey_screen[:, :80][::3, :] = 20  # stripes of "text lines"
    board = choose_board_rectangle(SCREEN_AREA, 480, 330, [], busyness_map_from_grey(grey_screen))
    assert board[0] >= 640 - 40


def test_board_stays_close_to_the_subject_when_space_allows():
    subject_top_left = (40.0, 40.0, 200.0, 120.0)
    board = choose_board_rectangle(SCREEN_AREA, 400, 260, [subject_top_left], busyness_map=None)
    board_center_x = board[0] + board[2] / 2
    assert board_center_x < 640
    assert not boxes_overlap(as_box(board), subject_top_left)


def test_board_fits_inside_the_screen_area():
    board = choose_board_rectangle(SCREEN_AREA, 2000, 2000, [], busyness_map=None)
    left, top, width, height = board
    assert left >= 0 and top >= 0 and left + width <= 1280 and top + height <= 672
