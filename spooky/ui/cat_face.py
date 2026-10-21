"""
Spooky's mascot: a cute cat face drawn with QPainter, so it stays sharp at any
size and its eyes can blink. Used by the buddy overlay and the tray icon.

Every measurement is a fraction of face_size (the head's width), so the same
drawing works for the 30 px buddy and the 64 px tray icon.
"""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPen

from spooky.ui.design_system import (
    CAT_BLUSH_COLOR,
    CAT_EYE_COLOR,
    CAT_EYE_SPARKLE_COLOR,
    CAT_FUR_COLOR,
    CAT_INNER_EAR_COLOR,
    CAT_NOSE_COLOR,
    CAT_OUTLINE_COLOR,
)

# How far the face reaches above and below its center, as a fraction of face_size.
# Callers use these to center the whole cat (ears included) in a box.
CAT_FACE_TOP_EXTENT = 0.58
CAT_FACE_BOTTOM_EXTENT = 0.46


def _ear_path(face_size: float, side: int, inset: float) -> QPainterPath:
    """side is -1 for the left ear, +1 for the right. inset shrinks it toward its middle for the pink inside."""
    ear_corners = [
        QPointF(side * 0.46 * face_size, -0.08 * face_size),
        QPointF(side * 0.38 * face_size, -0.58 * face_size),
        QPointF(side * 0.06 * face_size, -0.33 * face_size),
    ]
    ear_middle = QPointF(
        sum(corner.x() for corner in ear_corners) / 3, sum(corner.y() for corner in ear_corners) / 3
    )
    inset_corners = [ear_middle + (corner - ear_middle) * (1.0 - inset) for corner in ear_corners]
    ear_path = QPainterPath(inset_corners[0])
    ear_path.lineTo(inset_corners[1])
    ear_path.lineTo(inset_corners[2])
    ear_path.closeSubpath()
    return ear_path


def paint_cat_face(
    painter: QPainter,
    center: QPointF,
    face_size: float,
    eye_openness: float = 1.0,
    draw_whiskers: bool = True,
) -> None:
    """Draws the cat centered on `center`. eye_openness goes from 1.0 (open) to 0.0 (shut)."""
    painter.save()
    painter.translate(center)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    outline_width = max(1.0, face_size * 0.045)

    # Head and ears as one shape, so a single outline goes around the whole
    # silhouette instead of crossing where the ears meet the head.
    head_path = QPainterPath()
    head_path.addEllipse(QRectF(-0.5 * face_size, -0.36 * face_size, face_size, 0.82 * face_size))
    silhouette_path = head_path.united(_ear_path(face_size, -1, 0.0)).united(_ear_path(face_size, 1, 0.0))

    outline_pen = QPen(CAT_OUTLINE_COLOR, outline_width)
    outline_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.fillPath(silhouette_path, CAT_FUR_COLOR)
    painter.strokePath(silhouette_path, outline_pen)
    painter.fillPath(_ear_path(face_size, -1, 0.45), CAT_INNER_EAR_COLOR)
    painter.fillPath(_ear_path(face_size, 1, 0.45), CAT_INNER_EAR_COLOR)

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(CAT_BLUSH_COLOR)
    for side in (-1, 1):
        painter.drawEllipse(QPointF(side * 0.30 * face_size, 0.20 * face_size), 0.08 * face_size, 0.05 * face_size)

    _paint_eyes(painter, face_size, eye_openness)

    nose_path = QPainterPath(QPointF(-0.05 * face_size, 0.11 * face_size))
    nose_path.lineTo(0.05 * face_size, 0.11 * face_size)
    nose_path.lineTo(0, 0.165 * face_size)
    nose_path.closeSubpath()
    nose_pen = QPen(CAT_NOSE_COLOR, face_size * 0.03)
    nose_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.fillPath(nose_path, CAT_NOSE_COLOR)
    painter.strokePath(nose_path, nose_pen)

    # The little "w" mouth: two small arcs hanging off the bottom of the nose.
    feature_pen = QPen(CAT_OUTLINE_COLOR, max(0.8, face_size * 0.035))
    feature_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(feature_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    mouth_arc_width = 0.09 * face_size
    for arc_left in (-mouth_arc_width, 0.0):
        painter.drawArc(
            QRectF(arc_left, 0.125 * face_size, mouth_arc_width, 0.09 * face_size), 180 * 16, 180 * 16
        )

    if draw_whiskers:
        whisker_pen = QPen(CAT_OUTLINE_COLOR, max(0.7, face_size * 0.025))
        whisker_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(whisker_pen)
        for side in (-1, 1):
            whisker_root_x = side * 0.34 * face_size
            whisker_tip_x = side * 0.64 * face_size
            painter.drawLine(QPointF(whisker_root_x, 0.14 * face_size), QPointF(whisker_tip_x, 0.09 * face_size))
            painter.drawLine(QPointF(whisker_root_x, 0.19 * face_size), QPointF(whisker_tip_x, 0.22 * face_size))

    painter.restore()


def _paint_eyes(painter: QPainter, face_size: float, eye_openness: float) -> None:
    eye_width = 0.14 * face_size
    open_eye_height = 0.19 * face_size
    for side in (-1, 1):
        eye_center = QPointF(side * 0.20 * face_size, -0.01 * face_size)
        if eye_openness < 0.2:
            # Shut: a happy little downward curve instead of a squashed oval.
            closed_eye_pen = QPen(CAT_EYE_COLOR, max(1.0, face_size * 0.045))
            closed_eye_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(closed_eye_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawArc(
                QRectF(eye_center.x() - eye_width / 2, eye_center.y() - 0.05 * face_size, eye_width, 0.08 * face_size),
                180 * 16,
                180 * 16,
            )
            continue

        eye_height = open_eye_height * eye_openness
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(CAT_EYE_COLOR)
        painter.drawEllipse(eye_center, eye_width / 2, eye_height / 2)
        if eye_openness > 0.6:
            painter.setBrush(CAT_EYE_SPARKLE_COLOR)
            sparkle_radius = 0.035 * face_size
            painter.drawEllipse(
                QPointF(eye_center.x() + 0.025 * face_size, eye_center.y() - 0.04 * face_size),
                sparkle_radius,
                sparkle_radius,
            )
