"""The last lesson is kept in RAM as timed visual marks, without screenshots or audio."""

import time

from PySide6.QtCore import QPointF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QPolygonF, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout, QWidget,
)

from spooky.ui.drawing_planner import PlannedDrawing
from spooky.ui.lesson_board import BOARD_KINDS, LessonBoard
from spooky.ui.model_view import ModelView
from spooky.ui.window_layering import exclude_from_screen_capture


class StudyPage(QWidget):
    """Replay the same pen paths as the live overlay, plus optional local notes."""

    def __init__(self):
        super().__init__()
        self.board = LessonBoard()
        self.marks = []
        self.now = 0.
        self.strokes = []
        self.writing = False
        self.setMinimumSize(260, 180)

    def reset(self):
        self.board.clear()
        self.marks.clear()
        self.strokes.clear()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if self.marks:
                self.board.paint(painter, self.rect(), self.marks, self.now, expanded=True)
            else:
                painter.setPen(QColor("#506887"))
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Space for your notes")
            painter.setPen(QPen(QColor("#D34433"), 2.7, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            for stroke in self.strokes:
                painter.drawPolyline(QPolygonF([QPointF(horizontal * self.width(), vertical * self.height())
                                                for horizontal, vertical in stroke]))
        finally:
            painter.end()

    def set_pen(self, enabled):
        self.writing = enabled
        self.setCursor(Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, event):
        if self.writing and event.button() == Qt.MouseButton.LeftButton:
            self.strokes.append([])
            self.strokes = self.strokes[-80:]
            self._append_point(event.position())

    def mouseMoveEvent(self, event):
        if self.writing and self.strokes and event.buttons() & Qt.MouseButton.LeftButton:
            self._append_point(event.position())

    def _append_point(self, point):
        if len(self.strokes[-1]) < 2048:
            self.strokes[-1].append((point.x() / self.width(), point.y() / self.height()))
            self.update()

    def undo(self):
        if self.strokes:
            self.strokes.pop()
            self.update()


def _button(label, callback, toggle=False):
    button = QPushButton(label)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setCheckable(toggle)
    if toggle:
        button.toggled.connect(callback)
    else:
        button.clicked.connect(callback)
    return button


class LessonStudio(QWidget):
    ask_about = Signal(str)
    available_changed = Signal(bool)

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("Spooky   /   Lesson studio")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet("""
            QWidget { color:#193050; font: 10pt 'Segoe UI'; }
            LessonStudio { background:#F2F6FD; }
            QLabel#heading { font-size:17px; font-weight:600; }
            QLabel#note { color:#405878; }
            QComboBox, QPushButton { background:white; border:1px solid #CBD9EB;
                border-radius:7px; padding:6px 10px; }
            QPushButton:hover, QComboBox:hover { border-color:#3975D3; }
            QPushButton:checked, QPushButton#primary { background:#195CD7; color:white; border-color:#195CD7; }
            QPushButton:disabled { color:#98A9BC; background:#EBF0F7; border-color:#DFE7F1; }
            QSlider::groove:horizontal { height:5px; background:#D5E1F1; border-radius:2px; }
            QSlider::sub-page:horizontal { background:#3671D9; }
            QSlider::handle:horizontal { background:#195CD7; width:14px; margin:-5px 0; border-radius:7px; }
        """)
        self.owner = None
        self.entries: list[PlannedDrawing] = []
        self.interactive = False
        self.live = False
        self.follow_focus = True
        self.current_focus = None
        self.now = 0.
        self.clock = QTimer(self, interval=32)
        self.clock.timeout.connect(self._tick)
        self.escape = QShortcut(QKeySequence("Escape"), self)
        self.escape.activated.connect(self.close)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(10)
        header = QHBoxLayout()
        self.heading = QLabel("Spooky   /   Whiteboard", objectName="heading")
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        self.heading.setMinimumWidth(0)
        header.addWidget(self.heading, 1)
        self.page = StudyPage()
        self.pen = _button("Pen", self.page.set_pen, True)
        header.addWidget(self.pen)
        header.addWidget(_button("Undo ink", self.page.undo))
        layout.addLayout(header)
        content = QHBoxLayout()
        content.setSpacing(8)
        self.view = ModelView()
        self.view.selected_part.connect(self._choose)
        self.view.user_moved.connect(self._take_control)
        content.addWidget(self.view, 6)
        content.addWidget(self.page, 5)
        layout.addLayout(content, 1)
        self.controls = QWidget()
        details = QVBoxLayout(self.controls)
        details.setContentsMargins(0, 0, 0, 0)
        actions = QHBoxLayout()
        self.parts = QComboBox()
        self.parts.setAccessibleName("Model parts")
        self.parts.setCursor(Qt.CursorShape.PointingHandCursor)
        self.parts.setMinimumContentsLength(10)
        self.parts.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.parts.textActivated.connect(self._select_from_list)
        actions.addWidget(self.parts, 1)
        self.isolate = _button("Isolate", self._isolate, True)
        self.spread = _button("Separate", self._spread, True)
        self.ask = _button("Ask Spooky", self._ask)
        self.ask.setObjectName("primary")
        for button in (self.isolate, self.spread, _button("Reset view", self._reset_view), self.ask):
            actions.addWidget(button)
        details.addLayout(actions)
        self.note = QLabel(objectName="note")
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setMinimumHeight(40)
        details.addWidget(self.note)
        layout.addWidget(self.controls)
        footer = QHBoxLayout()
        self.play = _button("Replay", self.toggle)
        self.back = _button("Back", self._previous_step)
        self.next = _button("Next", self._next_step)
        self.progress = QSlider(Qt.Orientation.Horizontal)
        self.progress.setAccessibleName("Lesson position")
        self.progress.setRange(0, 1000)
        self.progress.setCursor(Qt.CursorShape.PointingHandCursor)
        self.progress.valueChanged.connect(self._scrub)
        self.counter = QLabel()
        for widget in (self.play, self.back, self.progress, self.next, self.counter):
            footer.addWidget(widget)
        layout.addLayout(footer)
        self.controls.hide()
        self.view.hide()

    def forget(self):
        self.hide()
        self.clock.stop()
        self.entries.clear()
        self.owner = None
        self.page.reset()
        self.view.set_model(None)
        self.view.release_renderer()
        self.parts.clear()
        self.note.clear()
        self.heading.clear()
        self.current_focus = None
        self.available_changed.emit(False)

    def record(self, owner, drawings, expand=False) -> bool:
        """Claim the lesson marks only when a separate interactive board owns this turn."""
        marks = [item for item in drawings if item.kind in BOARD_KINDS | {"model", "focus", "clear"}]
        if owner is not self.owner:
            if not any(item.kind in BOARD_KINDS or item.kind == "model" for item in marks):
                return False
            self.forget()
            self.owner = owner
            self.live = self.follow_focus = True
            self.interactive = False
            self.available_changed.emit(True)
        self.entries.extend(marks[:max(0, 96 - len(self.entries))])
        if not self.interactive and (expand or any(item.kind == "model" for item in marks)):
            self.interactive = True
            self._open()
        if self.isVisible() and self.live:
            self._tick()
            if self.now < self.end:
                self.clock.start()
        return self.interactive

    def _open(self):
        screen = QApplication.screenAt(self.entries[0].screen_geometry.center()) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        self.resize(min(980, area.width() - 28), min(650, area.height() - 56))
        self.move(area.center() - self.rect().center())
        self.show()
        exclude_from_screen_capture(self)
        self.raise_()

    @property
    def end(self):
        return self.entries[-1].end_time

    def replay(self):
        if not self.entries:
            return
        self.interactive = True
        self._open()
        self._start(self.entries[0].start_time)

    def _start(self, position):
        self.live = False
        self.follow_focus = True
        self.current_focus = None
        self.started = time.monotonic() - position
        self.clock.start()
        self._tick()

    def toggle(self):
        if self.clock.isActive():
            self._pause()
        else:
            self._start(self.now if self.now < self.end else self.entries[0].start_time)

    def _pause(self):
        self.live = False
        self.clock.stop()
        self.play.setText("Play" if self.now < self.end else "Replay")

    def _previous_step(self):
        self.step(-1)

    def _next_step(self):
        self.step(1)

    def step(self, direction):
        targets = [item.end_time for item in self.entries]
        if direction < 0:
            self.now = max((target for target in targets if target < self.now - .01), default=targets[0])
        else:
            self.now = min((target for target in targets if target > self.now + .01), default=self.end)
        self._pause()
        self.follow_focus = True
        self._draw()

    def _scrub(self, value):
        if self.entries:
            start = self.entries[0].start_time
            self.now = start + (self.end - start) * value / 1000
            self._pause()
            self.follow_focus = True
            self._draw()

    def _tick(self):
        if not self.entries or not self.isVisible():
            self.clock.stop()
            return
        position = time.monotonic() if self.live else time.monotonic() - self.started
        self.now = min(self.end, position)
        at_end = self.now >= self.end
        if at_end:
            self.clock.stop()
        self.play.setText("Replay" if at_end else "Pause")
        self._draw()

    def _draw(self):
        visible = [item for item in self.entries if item.start_time <= self.now]
        self.counter.setText(f"{len(visible)} / {len(self.entries)}")
        start = self.entries[0].start_time
        self.progress.blockSignals(True)
        self.progress.setValue(round(1000 * (self.now - start) / max(.01, self.end - start)))
        self.progress.blockSignals(False)
        last_clear = max((index for index, item in enumerate(visible) if item.kind == "clear"), default=-1)
        page = visible[last_clear + 1:]
        self.page.marks = [item for item in page if item.kind in BOARD_KINDS]
        self.page.now = self.now
        self.page.update()
        model_index = next((index for index in reversed(range(len(page))) if page[index].model), None)
        model = page[model_index].model if model_index is not None else None
        if self.view.model is not model:
            self.view.set_model(model)
            self.view.setVisible(bool(model))
            self.controls.setVisible(bool(model))
            self.current_focus = None
            if model:
                self.parts.clear()
                self.parts.addItem("All parts")
                self.parts.addItems(list(dict.fromkeys(part.name for part in model.parts)))
                self._reset_view()
                self.follow_focus = True
        self.heading.setText(model.title if model else "Spooky   /   Whiteboard")
        if model and self.follow_focus:
            focus = next((item for item in reversed(page[model_index + 1:]) if item.kind == "focus"), None)
            if focus is not self.current_focus:
                self.current_focus = focus
                self._select(focus.text if focus else "")

    def _reset_view(self):
        self.spread.setChecked(False)
        self.isolate.setChecked(False)
        self.view.reset_view()
        self._select("")
        self.follow_focus = True

    def _take_control(self):
        self.follow_focus = False

    def _select_from_list(self, name):
        self._choose(name if self.parts.currentIndex() else "")

    def _choose(self, name):
        self._take_control()
        self._select(name)

    def _select(self, name):
        model = self.view.model
        if model is None:
            return
        index = model.index_of(name)
        part = model.parts[index] if index >= 0 else None
        self.view.selected = part.name if part else ""
        self.parts.setCurrentIndex(self.parts.findText(part.name) if part else 0)
        self.ask.setEnabled(bool(part))
        self.isolate.setEnabled(bool(part))
        if not part:
            self.isolate.setChecked(False)
        self.note.setText(part.note if part else "Drag to rotate. Scroll to zoom. Select a part to see how it works.")
        self.view.refresh()

    def _spread(self, enabled):
        self._take_control()
        self.view.spread = 1.65 if enabled else 1.
        self.view.refresh()

    def _isolate(self, enabled):
        self._take_control()
        self.view.isolate = enabled
        self.view.refresh()

    def _ask(self):
        if self.view.model and self.view.selected:
            self.ask_about.emit(f'Explain the role of "{self.view.selected}" in "{self.view.model.title}".')

    def hideEvent(self, event):
        self.clock.stop()
        super().hideEvent(event)
