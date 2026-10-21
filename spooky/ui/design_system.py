"""Shared colors and sizes. Small port of the parts of DesignSystem.swift the overlay uses."""

from PySide6.QtGui import QColor

OVERLAY_CURSOR_BLUE = QColor("#3380FF")
BUBBLE_TEXT_COLOR = QColor("#FFFFFF")

BUDDY_TRIANGLE_SIZE = 16.0
# Where the buddy sits relative to the real mouse pointer while following it.
BUDDY_OFFSET_FROM_MOUSE_X = 35
BUDDY_OFFSET_FROM_MOUSE_Y = 25
# Resting angle so the triangle reads as a little pointer.
BUDDY_RESTING_ROTATION_DEGREES = -35.0
