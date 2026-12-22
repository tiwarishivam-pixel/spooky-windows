"""Interactive view of a lesson. Expensive array work stays off the Qt thread."""

from concurrent.futures import ThreadPoolExecutor
import logging

from PySide6.QtCore import QPointF, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QImage, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from spooky.ai.lesson_model import LessonModel
from spooky.ui.solid_render import Frame, render

logger = logging.getLogger(__name__)


class ModelView(QWidget):
    selected_part = Signal(str)
    user_moved = Signal()

    def __init__(self):
        super().__init__()
        self.setAccessibleName("3D model. Drag or use arrow keys to rotate. Scroll to zoom.")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setMinimumSize(224, 180)
        self.model: LessonModel | None = None
        self.frame: Frame | None = None
        self.selected = ""
        self.displayed_selection = ""
        self.drag_start = None
        self.dragged = False
        self.renderer = None
        self.poll = QTimer(self, interval=12)
        self.poll.timeout.connect(self._present)
        self.future = None
        self.rendering = None
        self.pending = None
        self.failed = False
        self.reset_view()

    def reset_view(self):
        self.yaw = 25
        self.pitch = 20
        self.zoom = 1.0
        self.isolate = False
        self.spread = 1.0
        self.refresh()

    def set_model(self, model):
        if model is self.model:
            return
        self._cancel_render()
        self.model = model
        self.frame = None
        self.pending = None
        self.selected = ""
        self.drag_start = None
        self.reset_view()
        self.update()

    def refresh(self):
        if self.model is None or not self.isVisible():
            return
        # At most one frame running and one latest request. A long drag must
        # never fill a queue with obsolete frames or delay speech callbacks.
        limit = 320 if self.drag_start is not None else 760
        ratio = min(self.devicePixelRatioF(), limit / max(1, self.width(), self.height()))
        self.pending = (self.model, round(self.width() * ratio), round(self.height() * ratio),
                        self.yaw, self.pitch, self.zoom, self.selected, self.isolate, self.spread)
        self._dispatch()

    @property
    def busy(self):
        return self.future is not None

    def _cancel_render(self):
        self.poll.stop()
        if self.future is not None:
            self.future.cancel()
        self.rendering = self.pending = self.future = None

    def release_renderer(self):
        self._cancel_render()
        if self.renderer is not None:
            self.renderer.shutdown(wait=True, cancel_futures=True)
            self.renderer = None

    def _dispatch(self):
        if self.busy or self.pending is None:
            return
        self.rendering, self.pending = self.pending, None
        # Only immutable geometry and numbers cross threads. The studio
        # joins this worker when discarding its lesson or quitting.
        if self.renderer is None:
            self.renderer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lesson-render")
        self.future = self.renderer.submit(render, *self.rendering)
        self.poll.start()

    def _present(self):
        if self.future is None or not self.future.done():
            return
        self.poll.stop()
        try:
            self.frame = self.future.result()
        except Exception:
            logger.exception("Cannot draw lesson model")
            self.frame = None
        self.failed = self.frame is None
        self.displayed_selection = self.rendering[6]
        self.future = self.rendering = None
        self.update()
        self._dispatch()

    def hideEvent(self, event):
        self._cancel_render()
        super().hideEvent(event)

    def showEvent(self, event):
        self.refresh()

    def resizeEvent(self, event):
        self.refresh()

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            area = QRectF(self.rect())
            gradient = QRadialGradient(area.center(), max(area.width(), area.height()) * .72)
            gradient.setColorAt(0, QColor("#243F64"))
            gradient.setColorAt(1, QColor("#0C172C"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(gradient)
            painter.drawRoundedRect(area, 14, 14)
            painter.setPen(QPen(QColor("#364D6B"), 1.4))
            for horizontal in range(16, self.width() - 8, 26):
                for vertical in range(16, self.height() - 8, 26):
                    painter.drawPoint(horizontal, vertical)
            if self.frame is not None:
                pixels = self.frame.rgba
                image = QImage(pixels.data, pixels.shape[1], pixels.shape[0], pixels.strides[0],
                               QImage.Format.Format_RGBA8888)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawImage(area, image)
                if self.displayed_selection and self.frame.anchor:
                    self._paint_callout(painter)
            else:
                painter.setPen(QColor("#C9DEFF"))
                painter.drawText(area, Qt.AlignmentFlag.AlignCenter,
                                 "Model unavailable" if self.failed else "Building model…")
            painter.setPen(QColor("#CCDCF3"))
            painter.drawText(QPointF(14, 23), f"3D   /   {round(self.zoom * 100)}%")
            if self.width() > 350 and self.zoom <= 1.1:
                painter.drawText(QPointF(14, self.height() - 14), "Drag to rotate   ·   Scroll to zoom   ·   Click a part")
        finally:
            painter.end()

    def _paint_callout(self, painter):
        horizontal, vertical = self.frame.anchor
        point = QPointF(horizontal * self.width(), vertical * self.height())
        metrics = QFontMetricsF(painter.font())
        label = metrics.elidedText(self.displayed_selection, Qt.TextElideMode.ElideRight, self.width() * .55)
        width = metrics.horizontalAdvance(label) + 24
        left = self.width() - width - 16 if horizontal > .5 else 16
        top = 40 if vertical > .4 else self.height() - 74
        box = QRectF(left, top, width, metrics.height() + 12)
        elbow = QPointF(point.x(), box.center().y())
        painter.setPen(QPen(QColor("#BCDDFF"), 1.4))
        painter.drawLine(point, elbow)
        painter.drawLine(elbow, box.center())
        painter.setBrush(QColor("#195CD7"))
        painter.drawEllipse(point, 4.5, 4.5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#EDF5FF"))
        painter.drawRoundedRect(box, 8, 8)
        painter.setPen(QColor("#123563"))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start = event.position()
            self.dragged = False
            self.start_angles = self.yaw, self.pitch
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.drag_start is None:
            return
        delta = event.position() - self.drag_start
        if not self.dragged and delta.manhattanLength() < 4:
            return
        self.dragged = True
        self.yaw = (self.start_angles[0] + delta.x() * .55) % 360
        self.pitch = (self.start_angles[1] + delta.y() * .55) % 360
        self.user_moved.emit()
        self.refresh()

    def mouseReleaseEvent(self, event):
        if self.drag_start is None or event.button() != Qt.MouseButton.LeftButton:
            return
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.drag_start = None
        if self.dragged:
            self.refresh()
        elif self.frame is not None and self.model:
            index = self.frame.pick(event.position().x() / self.width(), event.position().y() / self.height())
            self.selected_part.emit(self.model.parts[index].name if index >= 0 else "")

    def zoom_by(self, factor):
        self.zoom = max(.45, min(3.5, self.zoom * factor))
        self.user_moved.emit()
        self.refresh()

    def wheelEvent(self, event):
        self.zoom_by(1.15 ** max(-4, min(4, event.angleDelta().y() / 120)))
        event.accept()

    def keyPressEvent(self, event):
        shift = {Qt.Key.Key_Left: (-12, 0), Qt.Key.Key_Right: (12, 0),
                 Qt.Key.Key_Up: (0, -12), Qt.Key.Key_Down: (0, 12)}.get(event.key())
        if shift:
            self.yaw += shift[0]
            self.pitch += shift[1]
            self.user_moved.emit()
            self.refresh()
        elif event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus):
            self.zoom_by(.83 if event.key() == Qt.Key.Key_Minus else 1.2)
        else:
            super().keyPressEvent(event)
