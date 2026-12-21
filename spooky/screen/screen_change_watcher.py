"""
Notices when the screen an answer is about stops matching it.

Drawings and the pointer are placed on what was on screen when the question
was asked. While Spooky answers, this watches the window in front:

  - another window or app comes to the front, or the same window suddenly
    looks mostly different without having scrolled (a new page or tab, a web
    app switching views): the page changed, and the answer no longer fits.
  - the content scrolled, or the window was dragged: the same things are
    still there, just moved, so the drawings should move with them.

Scrolling is measured by phase correlation: comparing two small grey
snapshots in the frequency domain gives the shift between them in one step.
Snapshots are read straight from the screen at their small size with GDI,
which is several times cheaper than grabbing the full screen and shrinking it.
Spooky's own windows are excluded from capture, so they never count as change.
"""

import ctypes
import logging
import os
import sys
import threading
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

import numpy
from PySide6.QtCore import QObject, QPointF, QRect, Signal

from spooky.screen.screen_capture import ScreenCapture

logger = logging.getLogger(__name__)

WATCH_INTERVAL_MILLISECONDS = 300
# Snapshots are this wide: plenty to see a scroll, small enough to compare in a few milliseconds.
SNAPSHOT_WIDTH_IN_PIXELS = 480
# A shift only counts when the correlation peak is this clear (0 to 1), and it
# must line the two snapshots up clearly better than not shifting at all.
MINIMUM_SHIFT_CONFIDENCE = 0.12
MINIMUM_DIFFERENCE_IMPROVEMENT = 0.35
# Tiles whose average brightness changed by more than this (0-255) count as changed.
CHANGED_TILE_BRIGHTNESS_THRESHOLD = 14.0
CHANGED_TILE_GRID_SIZE = 8
# More than this share of tiles changed, with no scroll to explain it: a new page.
PAGE_CHANGED_TILE_SHARE = 0.6

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GDI_SOURCE_COPY = 0x00CC0020
GDI_HALFTONE_STRETCH_MODE = 4


@dataclass(frozen=True)
class ForegroundWindowState:
    window_handle: int
    title: str
    # Windows physical pixels.
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top


def read_foreground_process_name_and_title() -> tuple[str, str] | None:
    """The front window's program ("excel.exe") and title, or None if it can't be read or is Spooky's own."""
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    window_handle = user32.GetForegroundWindow()
    if not window_handle:
        return None
    process_identifier = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window_handle, ctypes.byref(process_identifier))
    if process_identifier.value == os.getpid():
        return None
    process_handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, process_identifier.value)
    if not process_handle:
        return None
    try:
        path_buffer = ctypes.create_unicode_buffer(1024)
        path_length = wintypes.DWORD(1024)
        if not kernel32.QueryFullProcessImageNameW(process_handle, 0, path_buffer, ctypes.byref(path_length)):
            return None
    finally:
        kernel32.CloseHandle(process_handle)
    title_buffer = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(window_handle, title_buffer, 512)
    return Path(path_buffer.value).name, title_buffer.value


def read_foreground_window_state() -> ForegroundWindowState | None:
    """The window the user is working in, or None when it's Spooky's own (its panel) or there is none."""
    user32 = ctypes.windll.user32
    window_handle = user32.GetForegroundWindow()
    if not window_handle:
        return None
    process_identifier = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window_handle, ctypes.byref(process_identifier))
    if process_identifier.value == os.getpid():
        return None
    title_buffer = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(window_handle, title_buffer, 512)
    window_rectangle = wintypes.RECT()
    user32.GetWindowRect(window_handle, ctypes.byref(window_rectangle))
    return ForegroundWindowState(
        window_handle=int(window_handle),
        title=title_buffer.value,
        left=window_rectangle.left,
        top=window_rectangle.top,
        right=window_rectangle.right,
        bottom=window_rectangle.bottom,
    )


class BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def grab_grey_snapshot(
    physical_left: int, physical_top: int, physical_width: int, physical_height: int, snapshot_width: int, snapshot_height: int
) -> numpy.ndarray | None:
    """Reads a screen area (physical pixels) shrunk to snapshot size in one GDI copy, as grey 0-255."""
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    screen_device_context = user32.GetDC(0)
    memory_device_context = gdi32.CreateCompatibleDC(screen_device_context)
    snapshot_bitmap = gdi32.CreateCompatibleBitmap(screen_device_context, snapshot_width, snapshot_height)
    previous_object = gdi32.SelectObject(memory_device_context, snapshot_bitmap)
    try:
        # Halftone averages the pixels it shrinks away instead of skipping them, so text still registers.
        gdi32.SetStretchBltMode(memory_device_context, GDI_HALFTONE_STRETCH_MODE)
        gdi32.SetBrushOrgEx(memory_device_context, 0, 0, None)
        if not gdi32.StretchBlt(
            memory_device_context, 0, 0, snapshot_width, snapshot_height,
            screen_device_context, physical_left, physical_top, physical_width, physical_height,
            GDI_SOURCE_COPY,
        ):
            return None
        bitmap_header = BitmapInfoHeader()
        bitmap_header.biSize = ctypes.sizeof(BitmapInfoHeader)
        bitmap_header.biWidth = snapshot_width
        bitmap_header.biHeight = -snapshot_height  # negative: rows top to bottom
        bitmap_header.biPlanes = 1
        bitmap_header.biBitCount = 32
        pixel_buffer = (ctypes.c_ubyte * (snapshot_width * snapshot_height * 4))()
        if not gdi32.GetDIBits(
            memory_device_context, snapshot_bitmap, 0, snapshot_height, pixel_buffer, ctypes.byref(bitmap_header), 0
        ):
            return None
    finally:
        gdi32.SelectObject(memory_device_context, previous_object)
        gdi32.DeleteObject(snapshot_bitmap)
        gdi32.DeleteDC(memory_device_context)
        user32.ReleaseDC(0, screen_device_context)

    blue_green_red = numpy.frombuffer(pixel_buffer, dtype=numpy.uint8).reshape(snapshot_height, snapshot_width, 4)
    grey_values = (
        0.114 * blue_green_red[:, :, 0] + 0.587 * blue_green_red[:, :, 1] + 0.299 * blue_green_red[:, :, 2]
    )
    return grey_values.astype(numpy.uint8)


# MARK: - Snapshot comparison (plain numpy, unit-tested)


def estimate_content_shift(previous_snapshot: numpy.ndarray, current_snapshot: numpy.ndarray) -> tuple[int, int] | None:
    """
    How far the content moved between two same-sized grey snapshots, as
    (dx, dy) in snapshot pixels (positive = moved right / down). None when no
    clear single shift explains the change, or when nothing moved.
    """
    if previous_snapshot.shape != current_snapshot.shape or min(previous_snapshot.shape) < 16:
        return None
    previous_values = previous_snapshot.astype(numpy.float32)
    current_values = current_snapshot.astype(numpy.float32)
    # A window taper keeps the hard image edges from dominating the correlation.
    taper = numpy.outer(numpy.hanning(previous_values.shape[0]), numpy.hanning(previous_values.shape[1]))
    # Real-input FFTs: the snapshots are real, so half the spectrum is enough (about 3x faster).
    previous_spectrum = numpy.fft.rfft2((previous_values - previous_values.mean()) * taper)
    current_spectrum = numpy.fft.rfft2((current_values - current_values.mean()) * taper)
    cross_power = current_spectrum * numpy.conj(previous_spectrum)
    cross_power /= numpy.abs(cross_power) + 1e-9
    correlation = numpy.fft.irfft2(cross_power, s=previous_values.shape)

    peak_row, peak_column = numpy.unravel_index(numpy.argmax(correlation), correlation.shape)
    peak_confidence = float(correlation[peak_row, peak_column])
    snapshot_height, snapshot_width = correlation.shape
    # Peaks past the middle are negative shifts that wrapped around.
    shift_y = peak_row - snapshot_height if peak_row > snapshot_height // 2 else peak_row
    shift_x = peak_column - snapshot_width if peak_column > snapshot_width // 2 else peak_column
    if (shift_x, shift_y) == (0, 0) or peak_confidence < MINIMUM_SHIFT_CONFIDENCE:
        return None

    # Only trust it if lining the snapshots up this way actually makes them match better.
    unshifted_difference = _mean_difference_after_shift(previous_values, current_values, 0, 0)
    shifted_difference = _mean_difference_after_shift(previous_values, current_values, shift_x, shift_y)
    if unshifted_difference <= 0 or shifted_difference > unshifted_difference * (1 - MINIMUM_DIFFERENCE_IMPROVEMENT):
        return None
    return (int(shift_x), int(shift_y))


def _mean_difference_after_shift(
    previous_values: numpy.ndarray, current_values: numpy.ndarray, shift_x: int, shift_y: int
) -> float:
    """Average brightness difference where the previous snapshot, moved by the shift, overlaps the current one."""
    height, width = previous_values.shape
    if abs(shift_x) >= width or abs(shift_y) >= height:
        return float("inf")
    previous_overlap = previous_values[max(0, -shift_y) : height - max(0, shift_y), max(0, -shift_x) : width - max(0, shift_x)]
    current_overlap = current_values[max(0, shift_y) : height - max(0, -shift_y), max(0, shift_x) : width - max(0, -shift_x)]
    return float(numpy.mean(numpy.abs(previous_overlap - current_overlap)))


def changed_tile_share(previous_snapshot: numpy.ndarray, current_snapshot: numpy.ndarray) -> float:
    """Share (0 to 1) of an 8x8 grid of tiles whose average brightness noticeably changed."""
    if previous_snapshot.shape != current_snapshot.shape:
        return 1.0
    height, width = previous_snapshot.shape
    changed_tile_count = 0
    for row_index in range(CHANGED_TILE_GRID_SIZE):
        for column_index in range(CHANGED_TILE_GRID_SIZE):
            row_slice = slice(row_index * height // CHANGED_TILE_GRID_SIZE, (row_index + 1) * height // CHANGED_TILE_GRID_SIZE)
            column_slice = slice(
                column_index * width // CHANGED_TILE_GRID_SIZE, (column_index + 1) * width // CHANGED_TILE_GRID_SIZE
            )
            tile_difference = numpy.mean(
                numpy.abs(
                    previous_snapshot[row_slice, column_slice].astype(numpy.float32)
                    - current_snapshot[row_slice, column_slice].astype(numpy.float32)
                )
            )
            if tile_difference > CHANGED_TILE_BRIGHTNESS_THRESHOLD:
                changed_tile_count += 1
    return changed_tile_count / (CHANGED_TILE_GRID_SIZE * CHANGED_TILE_GRID_SIZE)


# MARK: - Waiting for the screen to settle

# Walkthroughs look again only once the screen has stopped changing for this
# long (a page finished loading, a menu finished opening), but never wait longer
# than the timeout: some pages animate forever.
SETTLE_CHECK_INTERVAL_SECONDS = 0.12
SETTLE_QUIET_SECONDS = 0.5
SETTLE_TIMEOUT_SECONDS = 6.0
SETTLE_SNAPSHOT_WIDTH_IN_PIXELS = 240
# Average change (0-255) below which two snapshots count as the same: a blinking
# text cursor or a spinner's last frames stay under it.
SETTLED_MEAN_DIFFERENCE = 1.5


def is_settled_difference(previous_snapshot: numpy.ndarray, current_snapshot: numpy.ndarray) -> bool:
    if previous_snapshot.shape != current_snapshot.shape:
        return False
    mean_difference = numpy.mean(numpy.abs(previous_snapshot.astype(numpy.float32) - current_snapshot.astype(numpy.float32)))
    return float(mean_difference) < SETTLED_MEAN_DIFFERENCE


def wait_for_screen_to_settle(physical_screen_area: QRect, stop_event: threading.Event) -> bool:
    """
    Blocks (run it on a background thread) until the screen area has looked the
    same for SETTLE_QUIET_SECONDS. Returns False on the timeout or when stopped.
    """
    snapshot_height = max(16, round(SETTLE_SNAPSHOT_WIDTH_IN_PIXELS * physical_screen_area.height() / max(1, physical_screen_area.width())))
    previous_snapshot = None
    quiet_seconds = 0.0
    waited_seconds = 0.0
    while waited_seconds < SETTLE_TIMEOUT_SECONDS:
        if stop_event.wait(SETTLE_CHECK_INTERVAL_SECONDS):
            return False
        waited_seconds += SETTLE_CHECK_INTERVAL_SECONDS
        current_snapshot = grab_grey_snapshot(
            physical_screen_area.x(), physical_screen_area.y(), physical_screen_area.width(), physical_screen_area.height(),
            SETTLE_SNAPSHOT_WIDTH_IN_PIXELS, snapshot_height,
        )
        if current_snapshot is None:
            continue
        if previous_snapshot is not None and is_settled_difference(previous_snapshot, current_snapshot):
            quiet_seconds += SETTLE_CHECK_INTERVAL_SECONDS
            if quiet_seconds >= SETTLE_QUIET_SECONDS:
                return True
        else:
            quiet_seconds = 0.0
        previous_snapshot = current_snapshot
    logger.info("Screen still changing after %.0f s; looking anyway", SETTLE_TIMEOUT_SECONDS)
    return False


# MARK: - Watcher


class ScreenChangeWatcher(QObject):
    """
    Started on the main thread when the screenshot for a question is taken.
    The grabbing and comparing (tens of milliseconds each time) runs on a
    background thread so the buddy's animation never stutters; that thread
    only reports what it saw, and every bit of state changes on the main thread.
    """

    # Logical pixels the watched content moved by since the last signal.
    content_moved = Signal(float, float)
    # Why the screen no longer matches the answer, for the log.
    page_changed = Signal(str)
    # From the background thread: (watch number, moved x, moved y, page-change reason or "").
    _observation_from_watch_thread = Signal(int, float, float, str)

    def __init__(self) -> None:
        super().__init__()
        self._observation_from_watch_thread.connect(self._apply_observation)
        self.watch_number = 0
        self.stop_watch_event: threading.Event | None = None
        # Total movement since the screenshot, in logical pixels (main thread).
        self.total_content_offset = QPointF(0, 0)
        # Read by the response thread too; only ever set on the main thread.
        self.has_page_changed = False

    @property
    def is_watching(self) -> bool:
        return self.stop_watch_event is not None and not self.stop_watch_event.is_set()

    def start_watching(self, screen_captures: list[ScreenCapture]) -> None:
        """Takes the window in front, as it is right now (the moment of the screenshot), as what the answer is about."""
        self.stop_watching()
        self.total_content_offset = QPointF(0, 0)
        self.has_page_changed = False
        baseline_window_state = read_foreground_window_state()
        if baseline_window_state is None:
            return
        watched_screen_capture = _screen_capture_holding_window(screen_captures, baseline_window_state)
        self.watch_number += 1
        self.stop_watch_event = threading.Event()
        watch_thread = _WatchThread(
            watch_number=self.watch_number,
            baseline_window_state=baseline_window_state,
            screen_rectangle=QRect(
                # Qt keeps a screen's top-left corner the same in logical and physical pixels.
                watched_screen_capture.screen_geometry.topLeft(),
                watched_screen_capture.full_resolution_image.size(),
            ),
            device_pixel_ratio=watched_screen_capture.device_pixel_ratio,
            stop_watch_event=self.stop_watch_event,
            report_observation=self._observation_from_watch_thread.emit,
        )
        threading.Thread(target=watch_thread.run, name="screen-change-watch", daemon=True).start()

    def stop_watching(self) -> None:
        if self.stop_watch_event is not None:
            # Invalidate any observation already queued on the GUI thread.
            self.watch_number += 1
            self.stop_watch_event.set()
            self.stop_watch_event = None

    def _apply_observation(self, watch_number: int, moved_x: float, moved_y: float, page_change_reason: str) -> None:
        if watch_number != self.watch_number or self.has_page_changed:
            return  # from a watch that has since been stopped or replaced
        if page_change_reason:
            self.has_page_changed = True
            self.stop_watching()
            logger.info("Screen changed under the answer")
            self.page_changed.emit(page_change_reason)
            return
        self.total_content_offset += QPointF(moved_x, moved_y)
        self.content_moved.emit(moved_x, moved_y)


def _screen_capture_holding_window(
    screen_captures: list[ScreenCapture], window_state: ForegroundWindowState
) -> ScreenCapture:
    window_center_x = (window_state.left + window_state.right) / 2
    window_center_y = (window_state.top + window_state.bottom) / 2
    for screen_capture in screen_captures:
        window_center = screen_capture.physical_to_logical(window_center_x, window_center_y)
        if screen_capture.screen_geometry.contains(window_center.toPoint()):
            return screen_capture
    return next((capture for capture in screen_captures if capture.is_cursor_screen), screen_captures[0])


class _WatchThread:
    """The background half of the watcher: grabs, compares and reports, nothing else."""

    def __init__(
        self,
        watch_number: int,
        baseline_window_state: ForegroundWindowState,
        screen_rectangle: QRect,
        device_pixel_ratio: float,
        stop_watch_event: threading.Event,
        report_observation,
    ) -> None:
        self.watch_number = watch_number
        self.baseline_window_state = baseline_window_state
        self.screen_rectangle = screen_rectangle
        self.device_pixel_ratio = device_pixel_ratio
        self.stop_watch_event = stop_watch_event
        self.report_observation = report_observation
        self.snapshot_width = SNAPSHOT_WIDTH_IN_PIXELS
        self.snapshot_height = SNAPSHOT_WIDTH_IN_PIXELS
        self.previous_snapshot: numpy.ndarray | None = None

    def run(self) -> None:
        try:
            window_area = self._visible_window_area(self.baseline_window_state)
            if window_area is None:
                return
            self.snapshot_height = max(16, round(SNAPSHOT_WIDTH_IN_PIXELS * window_area.height() / window_area.width()))
            self.previous_snapshot = self._grab_snapshot(window_area)
            while self.previous_snapshot is not None and not self.stop_watch_event.wait(WATCH_INTERVAL_MILLISECONDS / 1000):
                if self._check_for_changes():
                    return
        except Exception:
            logger.exception("Screen change watch stopped")

    def _visible_window_area(self, window_state: ForegroundWindowState) -> QRect | None:
        """The part of the window on the watched screen, in global physical pixels."""
        window_rectangle = QRect(window_state.left, window_state.top, window_state.width, window_state.height)
        visible_area = window_rectangle.intersected(self.screen_rectangle)
        if visible_area.width() < 64 or visible_area.height() < 64:
            return None
        return visible_area

    def _grab_snapshot(self, window_area: QRect) -> numpy.ndarray | None:
        return grab_grey_snapshot(
            window_area.x(), window_area.y(), window_area.width(), window_area.height(),
            self.snapshot_width, self.snapshot_height,
        )

    def _check_for_changes(self) -> bool:
        """One look at the screen. Returns True once the page has changed and watching is over."""
        current_window_state = read_foreground_window_state()
        baseline_window_state = self.baseline_window_state
        if current_window_state is None:
            return False  # Spooky's own panel is in front for a moment; nothing to compare.

        if current_window_state.window_handle != baseline_window_state.window_handle:
            self.report_observation(self.watch_number, 0.0, 0.0, "switched to another window")
            return True
        if (current_window_state.width, current_window_state.height) != (
            baseline_window_state.width,
            baseline_window_state.height,
        ):
            self.report_observation(self.watch_number, 0.0, 0.0, "window resized")
            return True

        window_moved_x = current_window_state.left - baseline_window_state.left
        window_moved_y = current_window_state.top - baseline_window_state.top
        if window_moved_x or window_moved_y:
            self.baseline_window_state = current_window_state
            self.report_observation(
                self.watch_number, window_moved_x / self.device_pixel_ratio, window_moved_y / self.device_pixel_ratio, ""
            )

        window_area = self._visible_window_area(current_window_state)
        current_snapshot = self._grab_snapshot(window_area) if window_area is not None else None
        if current_snapshot is None or current_snapshot.shape != self.previous_snapshot.shape:
            return False

        content_shift = estimate_content_shift(self.previous_snapshot, current_snapshot)
        if content_shift is not None:
            snapshot_scale = window_area.width() / current_snapshot.shape[1]
            self.report_observation(
                self.watch_number,
                content_shift[0] * snapshot_scale / self.device_pixel_ratio,
                content_shift[1] * snapshot_scale / self.device_pixel_ratio,
                "",
            )
        elif changed_tile_share(self.previous_snapshot, current_snapshot) > PAGE_CHANGED_TILE_SHARE:
            self.report_observation(self.watch_number, 0.0, 0.0, "new page")
            return True
        # Small changes in place (a blinking cursor, a playing video) just become the new reference.
        self.previous_snapshot = current_snapshot
        return False
