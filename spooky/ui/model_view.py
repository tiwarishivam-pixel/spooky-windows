"""Interactive view of a lesson. Expensive array work stays off the Qt thread."""

import logging

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from spooky.ai.lesson_model import LessonModel
from spooky.ui.solid_render import Frame, render

logger = logging.getLogger(__name__)


class _Result(QObject):
    ready = Signal(object, object)


class _RenderTask(QRunnable):
    def __init__(self, request, result):
        super().__init__()
        self.request = request
        self.result = result

    def run(self):
        try:
            frame = render(*self.request)
        except Exception:
            logger.exception("Cannot draw lesson model")
            frame = None
        self.result.ready.emit(self.request, frame)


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
        self.drag_start = None
        self.dragged = False
        self.result = _Result()
        self.result.ready.connect(self._present, Qt.ConnectionType.QueuedConnection)
        self.busy = False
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

    def _dispatch(self):
        if self.busy or self.pending is None:
            return
        request, self.pending = self.pending, None
        self.busy = True
        QThreadPool.globalInstance().start(_RenderTask(request, self.result))

    @Slot(object, object)
    def _present(self, request, frame):
        self.busy = False
        if request[0] is self.model:
            self.failed = frame is None
            self.frame = frame
            self.update()
        self._dispatch()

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
            else:
                painter.setPen(QColor("#C9DEFF"))
                painter.drawText(area, Qt.AlignmentFlag.AlignCenter,
                                 "Model unavailable" if self.failed else "Building model…")
            painter.setPen(QColor("#CCDCF3"))
            painter.drawText(QPointF(14, 23), f"3D   /   {round(self.zoom * 100)}%")
        finally:
            painter.end()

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
