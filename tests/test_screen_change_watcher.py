import numpy

from spooky.screen.screen_change_watcher import PAGE_CHANGED_TILE_SHARE, changed_tile_share, estimate_content_shift


def make_page(height: int, width: int, seed: int) -> numpy.ndarray:
    """A fake web page: blocks of flat colour, like text lines, buttons and images."""
    random_generator = numpy.random.default_rng(seed)
    page = numpy.full((height, width), 245, dtype=numpy.uint8)
    for _ in range(height * width // 900):
        top, left = random_generator.integers(0, height - 12), random_generator.integers(0, width - 40)
        block_height, block_width = random_generator.integers(4, 12), random_generator.integers(10, 40)
        page[top : top + block_height, left : left + block_width] = random_generator.integers(0, 200)
    return page


LONG_PAGE = make_page(900, 480, seed=1)


def test_scrolling_down_is_measured_as_content_moving_up():
    before_scroll = LONG_PAGE[100:370]
    after_scroll = LONG_PAGE[130:400]  # scrolled down 30 px, so everything moved up 30 px
    assert estimate_content_shift(before_scroll, after_scroll) == (0, -30)


def test_scrolling_up_is_measured_as_content_moving_down():
    assert estimate_content_shift(LONG_PAGE[200:470], LONG_PAGE[188:458]) == (0, 12)


def test_nothing_moved_gives_no_shift():
    assert estimate_content_shift(LONG_PAGE[100:370], LONG_PAGE[100:370].copy()) is None


def test_a_whole_new_page_is_not_a_scroll_and_counts_as_changed():
    first_page = LONG_PAGE[100:370]
    other_page = make_page(270, 480, seed=99)
    assert estimate_content_shift(first_page, other_page) is None
    assert changed_tile_share(first_page, other_page) > PAGE_CHANGED_TILE_SHARE


def test_a_small_area_changing_in_place_is_not_a_new_page():
    # Like a video playing in part of the window: not a scroll, not a page change.
    page = LONG_PAGE[100:370]
    page_with_playing_video = page.copy()
    page_with_playing_video[40:120, 60:220] = make_page(80, 160, seed=5)
    assert estimate_content_shift(page, page_with_playing_video) is None
    assert changed_tile_share(page, page_with_playing_video) < PAGE_CHANGED_TILE_SHARE
