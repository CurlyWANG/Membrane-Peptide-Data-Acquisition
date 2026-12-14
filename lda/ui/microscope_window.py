"""Temporary second view of the panel's live image and the main DAQ display."""
import time

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QPainter, QShortcut
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QLineEdit, QProgressBar,
                               QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ..analysis.decimate import minmax

KEY = "camera/large/"


def default_rect(area):
    width = min(1218, max(760, area.width() - 318))
    return QRect(area.right() - width - 17, area.top() + 34, width, area.height() - 46)


def button(row, title, action):
    widget = QToolButton(text=title)
    widget.clicked.connect(action)
    row.addWidget(widget)
    return widget


def flexible(row):
    label = QLabel()
    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    row.addWidget(label, 1)
    return label


class Canvas(QWidget):
    def __init__(self):
        super().__init__()
        self.image = None
        self.zoom = 0.0  # zero means fit
        self.offset = QPointF()
        self.cross = True
        self.overlay = QLabel(self)
        self.overlay.setStyleSheet("background: #172432; color: white; padding: 4px")
        # Age changes between frames. Keep those repaints off the image surface.
        self.overlay.setAttribute(Qt.WA_OpaquePaintEvent)
        self.overlay.move(8, 8)

    def scale(self):
        return self.zoom or min(self.width() / 1280, self.height() / 1024)

    def set_zoom(self, zoom):
        self.zoom = max(0., min(16., zoom))
        self.offset = QPointF()
        self.update()

    def magnify(self, factor):
        scale = self.scale()
        self.zoom = max(.1, min(16., scale * factor))
        self.offset *= self.zoom / scale
        self.update()

    def wheelEvent(self, event):
        self.magnify(1.2 ** (event.angleDelta().y() / 120))

    def mousePressEvent(self, event):
        self.anchor = event.position()

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self.offset += event.position() - self.anchor
            self.anchor = event.position()
            self.update()

    def mouseDoubleClickEvent(self, event):
        self.set_zoom(0.)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.black)
        if self.image is not None:
            size = self.image.size() * self.scale()
            dx = max(0, (size.width() - self.width()) / 2)
            dy = max(0, (size.height() - self.height()) / 2)
            self.offset = QPointF(max(-dx, min(dx, self.offset.x())), max(-dy, min(dy, self.offset.y())))
            target = QRectF(0, 0, size.width(), size.height())
            center = QRectF(self.rect()).center()
            target.moveCenter(center + self.offset)
            painter.drawImage(target, self.image)
            if self.cross:
                painter.setPen(Qt.cyan)
                for delta in (QPointF(15, 0), QPointF(0, 15)):
                    painter.drawLine(center - delta, center + delta)
        painter.end()


class MicroscopeWindow(QWidget):
    def __init__(self, main):
        super().__init__(main, Qt.Window | Qt.WindowStaysOnTopHint)
        self.setWindowTitle("Microscope view")
        self.main = main
        self.panel = p = main.microscope
        self.settings = p.settings
        self.setMinimumSize(760, 460)
        QShortcut("Esc", self, activated=self.close)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        layout.addLayout(top)
        self.context = flexible(top)
        self.context.setTextFormat(Qt.PlainText)
        self.pin = button(top, "On top", self.change_pin)
        self.pin.setCheckable(True)
        self.pin.setChecked(True)
        self.close_button = button(top, "Close (F8 / Esc)", self.close)
        stop = button(top, "Stop all (F12)", main.stop_all)
        stop.setStyleSheet(f"color:white; background:{main.theme['rec']}; padding:5px")
        state = QHBoxLayout()
        layout.addLayout(state)
        self.output = flexible(state)
        self.protocol = flexible(state)
        state.setStretch(0, 3)
        state.setStretch(1, 2)
        body = QHBoxLayout()
        layout.addLayout(body, 1)
        left = QVBoxLayout()
        body.addLayout(left, 1)
        actions = QHBoxLayout()
        left.addLayout(actions)
        self.live = button(actions, "Camera Live", lambda: self.invoke(p.live))
        self.live.setCheckable(True)
        self.status = flexible(actions)
        self.snapshot = button(actions, "Snapshot (F7)", lambda: self.invoke(p.snapshot_button))
        self.record = button(actions, "Record", self.toggle_movie)
        controls = QHBoxLayout()
        left.addLayout(controls)
        self.exposure = self.editor(controls, "Exp ms", p.exposure, 1)
        self.fps = QLabel()
        controls.addWidget(self.fps)
        self.gain = self.editor(controls, "Gain", p.gain, 4)
        self.auto = QCheckBox("Auto")
        self.auto.clicked.connect(lambda: self.invoke(p.auto))
        controls.addWidget(self.auto)
        self.canvas = Canvas()
        left.addWidget(self.canvas, 1)
        tools = QHBoxLayout()
        left.addLayout(tools)
        button(tools, "Fit", lambda: self.canvas.set_zoom(0.))
        button(tools, "1:1", lambda: self.canvas.set_zoom(1.))
        button(tools, "+", lambda: self.canvas.magnify(1.2))
        button(tools, "−", lambda: self.canvas.magnify(1 / 1.2))
        cross = QCheckBox("Crosshair", checked=True)
        cross.toggled.connect(self.crosshair)
        tools.addWidget(cross)
        self.focus = QProgressBar()
        self.focus.setRange(0, 1000)
        tools.addWidget(self.focus, 1)
        left.addWidget(QLabel("Turn the focus knob manually for a peak. LDA does not control focus."))
        self.build_current(body)
        self.canvas.set_zoom(self.settings.value(KEY + "zoom", 0., type=float))
        self.collapse(self.settings.value(KEY + "compact", False, type=bool))
        p.source_changed.connect(self.source_changed)
        self.last_plot = None
        self.unit = None
        self.subscribed = False
        self.subscriptions = [(p.camera_timer.timeout, self.frame),
                              (main.plot_timer.timeout, self.plot)]

    def editor(self, row, title, source, stretch):
        row.addWidget(QLabel(title))
        field = QLineEdit()
        field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        field.setMinimumWidth(42)
        field.setAccessibleName(title)
        row.addWidget(field, stretch)

        def commit():
            if field.isModified() and source.isEnabled():
                source.setText(field.text())
                source.setModified(True)
                source.editingFinished.emit()
                field.setModified(False)
                self.sync()

        field.editingFinished.connect(commit)
        return field

    def toggle_movie(self):
        if self.panel.video_button.isEnabled():
            self.panel.toggle_movie(dialog_parent=self)
            self.sync()

    def invoke(self, source):
        source.click()
        self.sync()

    def build_current(self, body):
        self.side = QWidget()
        body.addWidget(self.side)
        column = QVBoxLayout(self.side)
        column.setContentsMargins(0, 0, 0, 0)
        self.fold = button(column, "Collapse", lambda: self.collapse(not self.compact))
        self.readings = {}
        for key, title in (("i", "I"), ("r", "R"), ("cmd", "Cmd"), ("n", "RMS"), ("g", "G"),
                           ("Motor Z", "Motor Z"), ("Piezo Z", "Piezo Z")):
            line = QLabel()
            line.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.readings[key] = (line, title)
            column.addWidget(line)
            if key == "cmd":
                self.warning = QLabel("Cmd is not membrane voltage.")
                column.addWidget(self.warning)
        self.plot_widget = pg.PlotWidget(background=self.main.theme["plot_bg"])
        self.plot_widget.setMouseEnabled(x=False, y=False)
        self.plot_widget.hideButtons()
        self.plot_widget.setLabel("bottom", "Time", units="s")
        self.curve = self.plot_widget.plot(pen=self.main.theme["trace_i"])
        column.addWidget(self.plot_widget, 1)
        column.setAlignment(Qt.AlignTop)

    def collapse(self, compact):
        self.compact = compact
        self.side.setFixedWidth(112 if compact else 260)
        self.fold.setText("Expand" if compact else "Collapse")
        self.warning.setVisible(not compact)
        self.plot_widget.setVisible(not compact)
        for key, (line, _) in self.readings.items():
            line.setVisible(not compact or key in ("i", "r"))
        self.sync()

    def plot(self):
        if self.compact:
            return
        m = self.main.measure
        ring = self.main.ws.acquisition.ring
        if ring is None or not ring.end or not m.cur or m.cur.id not in m.idx:
            if self.last_plot is not None:
                self.curve.clear()
            self.last_plot = None
            return
        rate = self.main.ws.profile.sample_rate
        end = ring.end
        key = id(ring), end, m.cur.id
        if key == self.last_plot:
            return
        self.last_plot = key
        start, data = ring.get(end - int(5 * rate), end)
        x = (start + np.arange(data.shape[1]) - end) / rate
        y = m.cur.to_physical(data[m.idx[m.cur.id]])
        self.curve.setData(*minmax(x, y, 520), connect="finite")
        self.plot_widget.setXRange(-5, 0, padding=0)
        if self.unit != m.cur.unit:
            self.unit = m.cur.unit
            self.plot_widget.setLabel("left", f"I ({self.unit})")

    def sync(self):
        w, p = self.main, self.panel
        context = f"{p.cell_button.text()}   ·   {p.pipette_button.text()}   ·   Note   {p.note.text() or '—'}"
        self.context.setText(context)
        self.context.setToolTip(context)
        monitoring = "Monitoring" if w.monitor_b.isChecked() else "Idle"
        arm = "Armed" if w.arm_b.isChecked() else "Disarmed"
        rec = "Recording" if w.record_b.isChecked() else "Idle"
        self.output.setText(f"{monitoring}   ·   {arm} {w.ao_value.text()}   ·   DAQ {rec}")
        self.protocol.setText(w.pill_proto.text())
        for key, (line, name) in self.readings.items():
            value = w.ao_value.text() if key == "cmd" else w.measure.rows[key].text()
            if key.endswith(" Z") and (value == "—" or w.ws.recording.stage_trace is None):
                value = "— Not connected"
            line.setText(name + ("\n" if self.compact else "     ") + value)
            line.setToolTip(value)
        for target, source in ((self.live, p.live), (self.auto, p.auto), (self.record, p.video_button),
                               (self.snapshot, p.snapshot_button), (self.gain, p.gain), (self.exposure, p.exposure)):
            target.setEnabled(source.isEnabled() and not source.isHidden())
            target.setToolTip(source.toolTip())
            if isinstance(target, QLineEdit):
                if not target.isModified() or not target.isEnabled():
                    if target.text() != source.text():
                        target.setText(source.text())
                        target.setCursorPosition(0)
            else:
                target.setChecked(source.isChecked())
        self.record.setText(p.video_button.text())
        self.auto.setVisible(not p.auto.isHidden())
        self.fps.setText(p.fps.text())
        self.status.setText(p.status.text())
        self.status.setToolTip(p.status.toolTip())
        if p.full_frame is None:
            self.canvas.image = None
            self.canvas.overlay.hide()
            self.focus.setFormat("Focus —")
            self.focus.setValue(0)
            self.canvas.update()

    def frame(self):
        p = self.panel
        if p.full_frame is None:
            return
        age = max(0, (time.monotonic_ns() - p.arrival_ns) // 1_000_000)
        overlay = self.canvas.overlay
        overlay.setText(f"#{p.frame_number}   {age} ms")
        overlay.adjustSize()
        overlay.show()
        if self.canvas.image is not p.full_frame:
            self.canvas.image = p.full_frame
            self.focus.setFormat(f"Focus {p.sharpness:.3f}")
            self.focus.setValue(round(1000 * p.sharpness))
            self.canvas.update()

    def crosshair(self, checked):
        self.canvas.cross = checked
        self.canvas.update()

    def change_pin(self, checked):
        rect = self.geometry()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, checked)
        self.setGeometry(rect)
        self.show()
        self.activateWindow()

    def source_changed(self, direct):
        if not direct:
            self.close()

    def open_view(self):
        if not self.isVisible():
            screen = self.main.screen()
            area = screen.availableGeometry()
            self.display = (*area.getRect(), screen.devicePixelRatio(), screen.logicalDotsPerInch())
            rect = self.settings.value(KEY + "rect")
            if (self.settings.value(KEY + "screen") != str(self.display)
                    or not isinstance(rect, QRect) or not area.contains(rect)):
                rect = default_rect(area)
            self.setGeometry(rect)
            self.show()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event):
        super().showEvent(event)
        if not self.subscribed:
            self.subscribed = True
            self.panel.pause_drawing("In microscope view")
            for signal, callback in self.subscriptions:
                signal.connect(callback)
            if self.panel.camera_timer.isActive():
                self.panel._camera_frame()
            self.sync()
            self.frame()

    def hideEvent(self, event):
        if self.subscribed:
            self.subscribed = False
            for signal, callback in self.subscriptions:
                signal.disconnect(callback)
            for key, value in (("rect", self.geometry()), ("screen", str(self.display)),
                               ("zoom", self.canvas.zoom), ("compact", self.compact)):
                self.settings.setValue(KEY + key, value)
            self.panel.pause_drawing()
        super().hideEvent(event)

    def closeEvent(self, event):
        if self.isVisible():
            self.main.activateWindow()
        super().closeEvent(event)
