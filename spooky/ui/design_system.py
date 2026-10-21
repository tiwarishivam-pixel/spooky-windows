"""Shared colors and sizes. Small port of the parts of DesignSystem.swift the overlay uses."""

from PySide6.QtGui import QColor

OVERLAY_CURSOR_BLUE = QColor("#3380FF")
BUBBLE_TEXT_COLOR = QColor("#FFFFFF")

# Spooky the cat. Change these to restyle the mascot everywhere (buddy and tray icon).
CAT_FUR_COLOR = QColor("#FFB547")
CAT_OUTLINE_COLOR = QColor("#4A2E14")
CAT_INNER_EAR_COLOR = QColor("#FF9DB4")
CAT_BLUSH_COLOR = QColor(255, 120, 150, 110)
CAT_NOSE_COLOR = QColor("#FF6F91")
CAT_EYE_COLOR = QColor("#2A1A0E")
CAT_EYE_SPARKLE_COLOR = QColor("#FFFFFF")

# Width of the buddy's head in pixels. Ears and whiskers reach a little beyond it.
BUDDY_CAT_FACE_SIZE = 30.0
# Where the buddy sits relative to the real mouse pointer while following it.
BUDDY_OFFSET_FROM_MOUSE_X = 35
BUDDY_OFFSET_FROM_MOUSE_Y = 25
# How far the cat leans into the direction it is flying, and the curious head
# tilt it holds while pointing at something.
BUDDY_MAXIMUM_FLIGHT_LEAN_DEGREES = 18.0
BUDDY_POINTING_TILT_DEGREES = -12.0
