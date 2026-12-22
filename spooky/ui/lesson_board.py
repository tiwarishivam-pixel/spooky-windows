"""A click-through teaching surface painted on the existing per-monitor canvas."""

import math
import random

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QTextLayout, QTextOption

from spooky.ai.drawing_script_parser import DrawingCommand
from spooky.ui.drawing_planner import PlannedDrawing
from spooky.ui.hand_drawn_strokes import arrowhead_strokes, hand_drawn_loop, hand_drawn_path, rounded_box_outline

BOARD_KINDS = {"work", "sketch", "reference"}
INK = QColor("#184AA6")
ACCENT = QColor("#185BDB")
BOARD_INKS = {"blue": INK, "teal": QColor("#00796B"), "coral": QColor("#BB3D2F"), "purple": QColor("#7741BF")}

# Original single-line glyphs in writing order. A semicolon lifts the nib.
GLYPHS = {
    "0": "5,1 3,0 1,2 0,7 1,10 4,11 6,9 7,4 6,1 4,0 3,1",
    "1": "1,3 5,0 4,11;1,11 7,11",
    "2": "0,3 2,0 6,0 7,2 6,5 0,11 7,11",
    "3": "0,1 4,0 7,1 6,4 3,5 6,5 7,8 5,11 1,11 0,10",
    "4": "5,0 0,7 8,7;6,3 5,11",
    "5": "7,0 2,0 1,5 4,4 7,6 6,10 3,11 0,10",
    "6": "6,0 3,1 0,6 0,10 3,11 6,10 7,6 5,5 1,6",
    "7": "0,0 7,0 2,11;2,6 6,6",
    "8": "4,5 0,3 1,0 5,0 7,2 6,4 1,7 0,9 2,11 6,11 7,8 4,5",
    "9": "7,3 5,0 2,0 0,3 1,6 4,6 7,3 6,8 3,11",
    "x": "0,4 2,5 6,11;7,4 1,10 0,10",
    "y": "0,4 1,9 4,10 7,4 5,12 2,15 0,14",
    "z": "1,4 7,4 0,11 7,11",
    "a": "7,5 4,4 1,5 0,9 2,11 5,9 7,4 6,11",
    "b": "2,0 0,11 2,6 5,4 7,6 6,10 3,11 1,10",
    "c": "7,5 4,4 1,6 0,9 2,11 6,10",
    "+": "0,6 8,6;4,2 4,10",
    "-": "0,6 7,6",
    "=": "0,4 7,4;0,8 7,8",
    "×": "1,3 7,9;7,3 1,9",
    "÷": "4,2 4,2.5;0,6 8,6;4,9.5 4,10",
    "/": "7,0 0,12",
    ".": "3,10 3,11",
    "(": "6,0 3,3 2,7 3,10 5,13",
    ")": "1,0 4,3 5,7 4,10 2,13",
    "→": "0,6 9,6;5,2 9,6 5,10",
    "<": "7,2 0,6 7,10",
    ">": "0,2 7,6 0,10",
}
GLYPHS["−"] = GLYPHS["-"]


def _ink(width: float, color: QColor = INK) -> QPen:
    return QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)


def _font(size: int, handwritten: bool = False) -> QFont:
    font = QFont("Segoe Print" if handwritten else "Segoe UI")
    font.setPixelSize(size)
    font.setWeight(QFont.Weight.DemiBold)
    return font


def _marker(painter: QPainter, tip: QPointF) -> None:
    painter.save()
    painter.translate(tip)
    painter.rotate(38)
    painter.setPen(_ink(2.8, QColor("#102958")))
    painter.drawLine(QPointF(0, 0), QPointF(0, -9))
    painter.setBrush(QColor("#FAFCFF"))
    painter.setPen(_ink(1.6, QColor("#173867")))
    painter.drawRoundedRect(QRectF(-5, -42, 10, 35), 3, 3)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(ACCENT)
    painter.drawRoundedRect(QRectF(-5, -44, 10, 11), 2, 2)
    painter.drawRect(QRectF(-4.8, -15, 9.6, 6))
    painter.restore()


def _equation(text: str, width: float) -> QPainterPath | None:
    if not all(character in GLYPHS or character == " " for character in text):
        return None
    advance = sum(5 if character == " " else 10 for character in text)
    scale = min(1.8, width / max(1, advance))
    if scale < 1.18:
        return None
    path = QPainterPath()
    offset = 0
    for character in text:
        if character == " ":
            offset += 5
            continue
        for stroke in GLYPHS[character].split(";"):
            points = []
            for pair in stroke.split():
                horizontal, vertical = map(float, pair.split(","))
                points.append(QPointF((offset + horizontal + (11 - vertical) * 0.085) * scale, vertical * scale))
            path.moveTo(points[0])
            for index, point in enumerate(points[1:-1], 1):
                weight = 0.45 if character.isdigit() and character not in "1247" else 0.10
                path.lineTo(point + (points[index - 1] - point) * weight)
                path.quadTo(point, point + (points[index + 1] - point) * weight)
            path.lineTo(points[-1])
        offset += 10
    return path if not path.isEmpty() else None


def _line_layout(text: str, width: float) -> tuple[QPainterPath | QTextLayout, int]:
    equation = _equation(text, width - 3)
    if equation is not None:
        return equation, 42
    # Shape the entire string first so Indic vowel signs and ligatures stay in
    # place while the pen reveals a wrapped line.
    layout = QTextLayout(text, _font(20, handwritten=True))
    options = QTextOption()
    options.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(options)
    layout.beginLayout()
    height = 0
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        line.setPosition(QPointF(0, height))
        height += math.ceil(line.height())
    layout.endLayout()
    return layout, max(42, height + 10)


def _trace(painter, path, progress, thickness, color=INK):
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(_ink(thickness, color))
    painter.drawPath(path if progress >= 1 else path.trimmed(0, progress))
    if progress < 1:
        _marker(painter, path.pointAtPercent(path.percentAtLength(path.length() * progress)))


def _write(painter, layout, progress, height, color=INK):
    if isinstance(layout, QPainterPath):
        painter.translate(0, (height - 20) / 2)
        _trace(painter, layout, progress, 2.35, color)
        return
    painter.setPen(color)
    painter.translate(0, (height - layout.boundingRect().height()) / 2)
    remaining = progress * sum(layout.lineAt(index).naturalTextWidth() for index in range(layout.lineCount()))
    for index in range(layout.lineCount()):
        line = layout.lineAt(index)
        width = line.naturalTextWidth()
        if remaining >= width or progress >= 1:
            line.draw(painter, QPointF())
            remaining -= width
            continue
        painter.save()
        painter.setClipRect(QRectF(-2, line.y(), remaining + 2, line.height()), Qt.ClipOperation.IntersectClip)
        line.draw(painter, QPointF())
        painter.restore()
        _marker(painter, QPointF(remaining, line.y() + line.ascent() - 6 + math.sin(remaining * 0.45) * 4))
        break


def _sketch_path(part: DrawingCommand, index: int) -> QPainterPath:
    generator = random.Random(index)
    if part.shape == "rect":
        strokes = [rounded_box_outline(part.box, 8)]
    elif part.shape == "ellipse":
        strokes = [hand_drawn_loop(part.box, generator)]
    else:
        stroke = hand_drawn_path(list(part.points), part.shape == "curve", generator)
        strokes = [stroke]
        if part.shape == "arrow" and len(stroke) >= 2 and stroke[-1] != stroke[-2]:
            strokes.extend(arrowhead_strokes(stroke, head_length=15))
    path = QPainterPath()
    for stroke in strokes:
        if stroke:
            path.moveTo(*stroke[0])
            for point in stroke[1:]:
                path.lineTo(*point)
    return path


class LessonBoard:
    """Keep layout and reference data only until the current canvas clears."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.lines = {}
        self.diagram = None
        self.paths = []
        self.image = QImage()

    def _set_diagram(self, diagram):
        if self.diagram is diagram:
            return
        self.diagram = diagram
        self.paths = []
        self.image = QImage()
        if diagram and diagram.reference:
            self.image = QImage.fromData(diagram.reference.jpeg)
        elif diagram:
            self.paths = [
                _sketch_path(part, index) if part.shape != "label" else None
                for index, part in enumerate(diagram.parts)
            ]

    def _paint_diagram(self, painter: QPainter, area: QRectF, progress: float):
        painter.save()
        painter.setClipRect(area)
        painter.setBrush(QColor("#F1F6FF"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(area, 10, 10)
        if self.diagram.reference:
            reference = self.diagram.reference
            bounds = area.adjusted(6, 4, -6, -23)
            size = self.image.size().scaled(bounds.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRectF(0, 0, size.width(), size.height())
            target.moveCenter(bounds.center())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(target, self.image)
            font = _font(11)
            painter.setFont(font)
            painter.setPen(INK)
            credit = f"Wikimedia Commons · {reference.license_name} · {reference.file_name}"
            painter.drawText(area.adjusted(8, 0, -8, -4), Qt.AlignmentFlag.AlignBottom,
                             QFontMetricsF(font).elidedText(credit, Qt.TextElideMode.ElideRight, area.width() - 16))
        else:
            scale = min((area.width() - 14) / 600, (area.height() - 12) / 240)
            painter.translate(area.center() - QPointF(300 * scale, 120 * scale))
            painter.scale(scale, scale)
            for index, (part, path) in enumerate(zip(self.diagram.parts, self.paths)):
                fraction = min(1.0, progress * len(self.paths) - index)
                if fraction <= 0:
                    break
                if path is None:
                    font = _font(23, handwritten=True)
                    painter.setFont(font)
                    painter.setPen(BOARD_INKS[part.ink])
                    width = min(600, QFontMetricsF(font).horizontalAdvance(part.text) + 10)
                    left = max(0, min(600 - width, part.anchor[0] - width / 2))
                    top = max(0, min(196, part.anchor[1] - 22))
                    painter.drawText(QRectF(left, top, width, 44), Qt.AlignmentFlag.AlignCenter, part.text)
                else:
                    _trace(painter, path, fraction, 3.3, BOARD_INKS[part.ink])
        painter.restore()

    def paint(self, painter: QPainter, screen, drawings: list[PlannedDrawing], current_time: float,
              *, expanded: bool = False):
        width = min(600, max(285, round(screen.width() * 0.44)), screen.width() - 40)
        if expanded:
            width = screen.width() - 16
        available = screen.height() - (16 if expanded else 140)
        if width < 140 or available < 110:
            return
        left = screen.left() + 20 if drawings[0].board_side == "left" else screen.right() - width - 19
        if expanded:
            left = 8
            if getattr(self, "last_width", None) != width:
                self.lines.clear()
                self.last_width = width
        self._set_diagram(next((item for item in reversed(drawings) if item.kind != "work"), None))
        lines = [item for item in drawings if item.kind == "work"]
        rows = []
        height = 53
        for index in range(len(lines) - 1, max(-1, len(lines) - 7), -1):
            item = lines[index]
            if item.text not in self.lines:
                self.lines[item.text] = _line_layout(item.text, width - 78)
            layout, row_height = self.lines[item.text]
            if height + row_height + (100 if self.diagram else 0) > available and rows:
                break
            rows.append((index + 1, layout, item, row_height))
            height += row_height
        diagram_height = min(available - height, round(width * 0.45)) if self.diagram else 0
        painter.save()
        painter.translate(left, 8 if expanded else screen.top() + 56)
        painter.setPen(QPen(QColor("#A9BFDF"), 1.2))
        painter.setBrush(QColor("#FEFEFF"))
        painter.drawRoundedRect(QRectF(0, 0, width, height + max(0, diagram_height)), 16, 16)
        painter.setPen(ACCENT)
        painter.setFont(_font(14))
        painter.drawText(QPointF(19, 26), "Spooky  /  Whiteboard")
        painter.setPen(QPen(QColor("#DEE8F8"), 1))
        painter.drawLine(QPointF(16, 38), QPointF(width - 16, 38))
        if diagram_height > 40:
            self._paint_diagram(painter, QRectF(12, 44, width - 24, diagram_height - 5),
                                self.diagram.progress_at(current_time))
        row_top = 43 + max(0, diagram_height)
        for number, layout, item, row_height in reversed(rows):
            badge = QRectF(16, row_top + (row_height - 23) / 2, 23, 23)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ACCENT if number == len(lines) else QColor("#E6EFFB"))
            painter.drawEllipse(badge)
            painter.setFont(_font(12))
            painter.setPen(QColor("#FFFFFF") if number == len(lines) else INK)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(number))
            painter.save()
            painter.translate(52, row_top)
            _write(painter, layout, item.progress_at(current_time), row_height, BOARD_INKS[item.ink])
            painter.restore()
            row_top += row_height
        painter.restore()
