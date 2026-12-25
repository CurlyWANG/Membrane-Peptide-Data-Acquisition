"""Temporary second view of the panel's live image and the main DAQ display."""
import logging
import time
from html import escape

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QPainter, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QGridLayout, QHBoxLayout, QLabel,
                               QProgressBar, QPushButton,
                               QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from .recent_photos import RecentPhotos
from .panels.measurements import DAQ_ROWS
from .camera_controls import Controls, Overlay, Recovery, reserved_width, tabular
from ..analysis.decimate import minmax
from ..hardware.cameras.folder_watch import photo_stem

log = logging.getLogger(__name__)
KEY = "camera/large/"


def default_rect(area):
    width = min(1218, max(760, area.width() - 318))
    return QRect(area.right() - width - 17, area.top() + 34, width, area.height() - 46)


def card(parent):
    widget = QWidget(objectName="stripCard")
    parent.addWidget(widget)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(9, 6, 9, 6)
    layout.setSpacing(4)
    return layout


def button(row, title, action, style=None):
    widget = QPushButton(title, objectName=style) if style else QToolButton(text=title, objectName="chip")
    widget.clicked.connect(action)
    row.addWidget(widget)
    return widget


def flexible(row):
    label = QLabel()
    label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    row.addWidget(label, 1)
    return label


READING_COLORS = {"i": "trace_i", "cmd": "trace_v"}      # theme keys; the others use "text"


class MicroscopeReading(QLabel):
    """Keep the value and unit together, even in a 95 px collapsed cell."""

    # Include the two-decimal current display and the long forms covered by
    # the clipping tests. Measure both columns against the same bounds.
    SAMPLES = ("-99999.9 pA", "-999999.99 pA", "-9.999e+99 GΩ", "-9.999e-99 Ω", "— Not connected")
    NORMAL = (17, 12)

    def __init__(self, color):
        super().__init__(alignment=Qt.AlignLeft | Qt.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setTextFormat(Qt.RichText)
        self.color = None
        self.set_color(color)
        tabular(self)
        self.sizes = self.NORMAL
        self.compact = False
        self.value = None
        self.display("—")
        self.setMinimumHeight(self.sizeHint().height())

    def set_color(self, color):
        if self.color != color:
            self.color = color
            self.setStyleSheet(f"color: {color}")

    @staticmethod
    def _markup(value, sizes):
        digits, suffix = sizes
        number, _, unit = value.partition(" ")
        return (f'<span style="font-size:{digits}px; font-weight:600">{escape(number)}</span>'
                f' <span style="font-size:{suffix}px">{escape(unit)}</span>')

    def display(self, value):
        if self.value != value:
            self.value = value
            self.setToolTip(value)
            self.setText(self._markup(value, self.sizes))

    def _compact_sizes(self):
        probe = QLabel(textFormat=Qt.RichText)
        probe.setFont(self.font())
        width = self.contentsRect().width()
        for digits in range(17, 10, -1):
            sizes = digits, max(10, digits - 5)
            for sample in self.SAMPLES:
                probe.setText(self._markup(sample, sizes))
                if probe.sizeHint().width() > width:
                    break
            else:
                return sizes
        return 10, 9

    def set_compact(self, compact):
        self.compact = compact
        sizes = self._compact_sizes() if compact else self.NORMAL
        if sizes != self.sizes:
            self.sizes = sizes
            self.setText(self._markup(self.value, sizes))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.compact and event.size().width() != event.oldSize().width():
            self.set_compact(True)


class FilenameLabel(QLabel):
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        rect = self.contentsRect()
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideMiddle, rect.width())
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.end()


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
        tabular(self.overlay)
        self.overlay.hide()
        self.overlay_layout = None
        self.next_caption_ns = 0

    def show_caption(self, number, arrival_ns, now):
        actual = self.zoom == 1
        layout = self.width(), actual
        if layout != self.overlay_layout:
            self.overlay_layout = layout
            full = "Direct camera  ·  1280×1024  ·  Frame #{}  ·  Age {} ms"
            compact = "1280×1024 · #{} · Age {} ms"
            if actual:
                full += "  ·  1:1 (actual pixels)"
                compact += " · 1:1"
            available = max(0, self.width() - 16)
            for template in (full, compact):
                width = reserved_width(self.overlay, template.format(9999999, 999999)) + 10
                if width <= available:
                    break
            self.caption_format = template
            self.overlay.setFixedSize(min(width, available), self.overlay.fontMetrics().height() + 10)
        elif now < self.next_caption_ns and not self.overlay.isHidden():
            return
        self.next_caption_ns = now + 250_000_000
        age = max(0, (now - arrival_ns) // 1_000_000)
        self.overlay.setText(self.caption_format.format(number, age))
        self.overlay.show()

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
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setWindowTitle("Microscope view – LDA")
        self.close_reason = None
        self.main = main
        self.panel = p = main.microscope
        self.settings = p.settings
        self.setMinimumSize(760, 460)
        QShortcut("Esc", self, activated=lambda: self.close_view("Esc"))
        self.changing_pin = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 7, 8, 5)
        header = card(layout)
        top = QHBoxLayout()
        header.addLayout(top)
        self.controls = c = Controls(p, p.theme, self.toggle_movie)
        self.live, self.record, self.snapshot = c.live, c.record, c.snapshot
        self.exposure, self.gain, self.auto = c.exposure, c.gain, c.auto
        self.cell_button, self.pipette_button, self.note = c.cell, c.pipette, c.note
        self.note.textChanged.connect(p.note.setText)
        self.pipette_button.clicked.connect(p.pipette_button.click)
        self.top = top
        top.setSpacing(4)
        top.addWidget(c.status)
        top.addSpacing(8)
        top.addStretch()
        self.device_menu = QToolButton(text="≡")
        self.device_menu.setMenu(p.window_menu(self))
        self.device_menu.setPopupMode(QToolButton.InstantPopup)
        top.addWidget(self.device_menu)
        self.pin = button(top, "On top", self.change_pin)
        self.pin.setCheckable(True)
        self.pin.setChecked(True)
        self.close_button = button(top, "Close (F8 / Esc)", lambda: self.close_view("Close button"))
        self.stop = button(top, "Stop all (F12)", main.stop_all, "stopAll")
        naming = QHBoxLayout()
        naming.setSpacing(4)
        header.addLayout(naming)
        naming.addWidget(c.cell)
        naming.addWidget(c.pipette)
        naming.addSpacing(10)
        self.note_label = QLabel("Note")
        self.note_label.setBuddy(c.note)
        naming.addWidget(self.note_label)
        c.note.setMinimumWidth(220)
        c.note.setMaximumWidth(520)
        c.note.setFixedHeight(26)
        naming.addWidget(c.note, 3)
        self.context = FilenameLabel(objectName="muted")
        self.context.setTextFormat(Qt.PlainText)
        self.context.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        naming.addWidget(self.context, 2)
        self.summary_row = QHBoxLayout()
        header.addLayout(self.summary_row)
        self.summary = QWidget(header.parentWidget())
        state = QHBoxLayout(self.summary)
        state.setContentsMargins(0, 0, 0, 0)
        self.output = flexible(state)
        self.protocol = flexible(state)
        for label in (self.output, self.protocol):
            label.setStyleSheet("font-size:12px")
            tabular(label)
        state.setStretch(0, 3)
        state.setStretch(1, 2)
        body = QHBoxLayout()
        layout.addLayout(body, 1)
        left = card(body)
        body.setStretch(0, 1)
        self.control_grid = QGridLayout()
        left.addLayout(self.control_grid)
        self.actions = QWidget()
        actions = QHBoxLayout(self.actions)
        actions.setContentsMargins(0, 0, 0, 0)
        for widget, width in ((c.live, 94), (c.record, 110), (c.snapshot, 128)):
            widget.setFixedWidth(width)
            actions.addWidget(widget)
        self.control_grid.addWidget(self.actions, 0, 0, Qt.AlignLeft)
        self.parameters = QWidget()
        controls = QHBoxLayout(self.parameters)
        controls.setContentsMargins(0, 0, 0, 0)
        c.exposure.setFixedHeight(26)
        c.gain.setFixedHeight(26)
        c.exposure.setFixedWidth(94)
        c.gain.setFixedWidth(88)
        for widget in (QLabel("Exposure"), c.exposure, c.gain_label, c.gain, c.auto):
            controls.addWidget(widget)
        controls.addStretch()
        self.control_grid.setColumnStretch(1, 1)
        self.canvas = Canvas()
        self.overlay = Overlay(self.canvas, p)
        self.recovery = Recovery(self.canvas, p)
        self.last_info = None
        left.addWidget(self.canvas, 1)
        tools = QHBoxLayout()
        left.addLayout(tools)
        self.fit = button(tools, "Fit", lambda: self.canvas.set_zoom(0.))
        self.actual = button(tools, "1:1", lambda: self.canvas.set_zoom(1.))
        self.plus = button(tools, "+", lambda: self.canvas.magnify(1.2))
        self.minus = button(tools, "−", lambda: self.canvas.magnify(1 / 1.2))
        self.cross = QCheckBox("Crosshair", checked=True)
        self.cross.toggled.connect(self.crosshair)
        tools.addWidget(self.cross)
        tools.addStretch()
        tools.addWidget(QLabel("Focus", objectName="muted"))
        self.focus = QProgressBar(textVisible=False)
        self.focus.setRange(0, 1000)
        self.focus.setFixedHeight(4)
        self.focus.setMaximumWidth(110)
        self.focus.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        tools.addWidget(self.focus, 2)
        self.focus_value = QLabel("0.000", objectName="cardTitle")
        self.focus_value.setAccessibleName("Focus score")
        tools.addWidget(self.focus_value)
        tabular(self.focus_value)
        self.focus_value.setFixedWidth(reserved_width(self.focus_value, "0.000") + 6)
        self.focus_value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.next_focus_ns = 0
        self.build_current(body)
        footer = QHBoxLayout()
        layout.addLayout(footer)
        self.status = flexible(footer)
        self.status.setObjectName("caption")
        footer.addWidget(QLabel("F8 / Esc / × only hide this window. Live, recording and the camera connection continue.",
                                objectName="caption"))
        self.canvas.set_zoom(self.settings.value(KEY + "zoom", 0., type=float))
        self.collapse(self.settings.value(KEY + "compact", False, type=bool))
        p.source_changed.connect(self.source_changed)
        self.last_plot = None
        self.subscribed = False
        self.subscriptions = [(p.camera_timer.timeout, self.frame),
                              (main.plot_timer.timeout, self.plot)]

        p.changed.connect(self.sync_controls)
        p.flash.connect(self.refresh_frame_details)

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
        readings = card(column)
        readings.parentWidget().setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        heading = QHBoxLayout()
        readings.addLayout(heading)
        self.reading_title = QLabel("Readings", objectName="cardTitle")
        heading.addWidget(self.reading_title)
        heading.addStretch()
        self.fold = button(heading, "Collapse", lambda: self.collapse(not self.compact))
        grid = QGridLayout()
        grid.setVerticalSpacing(2)
        readings.addLayout(grid)
        self.readings = {}
        for index, (key, title) in enumerate((
                ("r", "Resistance"), ("i", "Current"), ("cmd", "Cmd · not membrane voltage"),
                ("n", "RMS noise"), ("Motor Z", "Motor Z"), ("g", "Conductance"), ("Piezo Z", "Piezo Z"))):
            caption = QLabel(title, objectName="caption")
            caption.setToolTip(title)
            caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            line = MicroscopeReading(self.main.theme[READING_COLORS.get(key, "text")])
            self.readings[key] = line, caption
            row, col = divmod(index, 2)
            grid.addWidget(caption, row * 2, col)
            grid.addWidget(line, row * 2 + 1, col)
            grid.setColumnStretch(col, 1)
        self.chart = card(column)
        column.setStretch(1, 1)
        title = QHBoxLayout()
        self.chart.addLayout(title)
        channel = self.main.measure.cur
        self.unit = channel.unit if channel else "pA"
        self.plot_title = QLabel(f"Live current I ({self.unit}) · last 5 s", objectName="cardTitle")
        title.addWidget(self.plot_title, 1)
        self.fit_y = button(title, "Fit Y", self.fit_current)
        self.plot_widget = pg.PlotWidget(background=self.main.theme["plot_bg"])
        self.plot_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.plot_widget.setMouseEnabled(x=False, y=True)
        self.plot_widget.hideButtons()
        self.plot_widget.getAxis("left").setWidth(46)
        self.plot_widget.setXRange(-5, 0, padding=0)
        self.plot_widget.showGrid(y=True, alpha=.12)
        for axis in ("left", "bottom"):
            self.plot_widget.getAxis(axis).setTextPen(self.main.theme["plot_fg"])
        self.curve = self.plot_widget.plot(pen=self.main.theme["trace_i"])
        self.chart.addWidget(self.plot_widget, 1)
        self.help = card(column)
        self.help.parentWidget().setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.help.addWidget(QLabel("Manual focus", objectName="cardTitle"))
        self.large_focus = QLabel("—")
        self.large_focus.setStyleSheet("font-size: 26px; font-weight: 600")
        tabular(self.large_focus)
        self.large_focus.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.help.addWidget(self.large_focus)
        hint = "Turn the focus knob by hand to find the peak. LDA does not control focus."
        self.help.addWidget(QLabel(hint, wordWrap=True, objectName="muted"))
        self.focus_value.setToolTip(hint)
        self.focus.setToolTip(hint)
        self.secondary = button(self.help, "Snapshot (F7)", lambda: self.invoke(self.panel.snapshot_button), "primary")
        self.photos = RecentPhotos(self.panel, self.panel.recent_photos)
        column.addWidget(self.photos, 1)
        self.chart.parentWidget().setMinimumHeight(110)
        self.chart.parentWidget().setMaximumHeight(265)
        self.photos.setEnabled(self.panel.photos.isEnabled())

    def fit_current(self):
        view = self.plot_widget.getViewBox()
        view.enableAutoRange(y=True)
        view.updateAutoRange()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()
        self.frame()
        self._overlay()

    def arrange(self):
        width = 212 if self.compact else min(460, max(280, self.width() - 752))
        self.side.setFixedWidth(width)
        # Reserve the two card margins, the inter-card gap and both groups.
        required = self.actions.sizeHint().width() + self.parameters.sizeHint().width() + 44
        narrow = self.width() - width < max(738, required)
        row, col = (1, 0) if narrow else (0, 1)
        if self.control_grid.itemAtPosition(row, col) is None:
            self.control_grid.removeWidget(self.parameters)
            self.control_grid.addWidget(self.parameters, row, col, 1, 2 if narrow else 1)
        self.close_button.setText("Close" if self.width() < 910 else "Close (F8 / Esc)")
        self.arrange_header()
        self.recovery.display(self.panel.lost, self.panel.releasing, self.panel.failed)
        self.readings["cmd"][1].setText("Cmd · not Vm" if width < 360 else "Cmd · not membrane voltage")

    def arrange_header(self):
        wide = self.width() >= 1060
        target = self.top if wide else self.summary_row
        if target.indexOf(self.summary) < 0:
            target.insertWidget(2 if wide else 0, self.summary, 1)
            self.summary.parentWidget().updateGeometry()
            self.layout().activate()

    def collapse(self, compact):
        self.compact = compact
        self.arrange()
        self.fold.setText("Expand current" if compact else "Collapse current")
        self.reading_title.setVisible(not compact)
        self.chart.parentWidget().setVisible(not compact)
        self.help.parentWidget().setVisible(compact)
        for key, (line, caption) in self.readings.items():
            line.setVisible(not compact or key in ("i", "r"))
            caption.setVisible(not compact or key in ("i", "r"))
        self.reading_title.parentWidget().layout().activate()
        self.side.layout().activate()
        for key in ("i", "r"):
            self.readings[key][0].set_compact(compact)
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
        y = self.main.ws.to_physical(m.cur, data[m.idx[m.cur.id]], start)
        self.curve.setData(*minmax(x, y, 520), connect="finite")
        self.plot_widget.setXRange(-5, 0, padding=0)
        if self.unit != m.cur.unit:
            self.unit = m.cur.unit
            self.plot_title.setText(f"Live current I ({self.unit}) · last 5 s")

    def sync(self):
        w, p = self.main, self.panel
        self.sync_controls()
        monitoring = "Monitoring" if w.monitor_b.isChecked() else "Idle"
        arm = "Armed" if w.arm_b.isChecked() else "Disarmed"
        rec = "Recording" if w.record_b.isChecked() else "Idle"
        self.output.setText(f"{monitoring} · {arm} {w.ao_value.text()} · DAQ {rec}")
        self.protocol.setText(w.protocol_status)
        self.output.setToolTip(self.output.text())
        self.protocol.setToolTip(self.protocol.text())
        for key, (line, _) in self.readings.items():
            value = w.ao_value.text() if key == "cmd" else w.measure.rows[key].text()
            if key.endswith(" Z") and (value == "—" or w.ws.recording.stage_trace is None):
                value = "— Not connected"
            line.display(value)
            color = READING_COLORS.get(key, "text")
            if w.measure.stale and key in DAQ_ROWS:
                color = "muted"
            elif w.measure.saturated and key == "i":
                color = "rec"
            line.set_color(w.theme[color])
        title = w.measure.last_title("Readings", "Last readings")
        self.reading_title.setToolTip(title)
        # The narrow column has no room for the full fault title beside the fold button.
        self.reading_title.setText(title.replace("readings · ", "· ") if self.side.width() < 360 else title)

    def sync_controls(self):
        p, c = self.panel, self.controls
        c.cell.setText(p.cell_button.text())
        c.pipette.setText(p.pipette_button.text())
        c.pipette.setChecked(p.pipette_button.isChecked())
        if c.note.text() != p.note.text():
            c.note.setText(p.note.text())
        try:
            self.context.setText(photo_stem(p.contexts[-1][4]) + ".tif")
        except ValueError as exc:
            self.context.setText(str(exc))
        self.context.setToolTip(self.context.text() + "\nExisting names receive a numeric suffix.")
        if self.last_info is not p.feed.info:
            self.last_info = p.feed.info
            c.readback(self.last_info)
        for target, source in ((self.live, p.live), (self.auto, p.auto), (self.record, p.video_button),
                               (self.snapshot, p.snapshot_button), (self.gain, p.gain), (self.exposure, p.exposure)):
            target.setEnabled(source.isEnabled() and not source.isHidden())
            target.setToolTip(source.toolTip())
        self.live.setChecked(p.live.isChecked())
        self.live.setText(p.live.text())
        c.recording(p.video_elapsed)
        self.secondary.setEnabled(self.snapshot.isEnabled())
        c.status.display(p.status.value)
        self.photos.setEnabled(p.photos.isEnabled())
        self.status.setText(p.feedback)
        self.recovery.display(p.lost, p.releasing, p.failed)
        self._overlay()
        if p.photo_mode:
            pixmap = getattr(p, "_pix", None)
            self.canvas.image = pixmap.toImage() if pixmap else None
            self.canvas.overlay.hide()
            self.canvas.update()
        elif p.feed.state == "pausing" and self.subscribed:
            self.refresh_frame_details()
        elif p.full_frame is None:
            self.canvas.image = None
            self.canvas.overlay.hide()
            self.focus_value.setText("—")
            self.large_focus.setText("—")
            self.next_focus_ns = 0
            self.focus.setValue(0)
            self.canvas.update()

    def _overlay(self):
        text, progress = self.panel.overlay_text()
        self.overlay.display("" if text.startswith("Age ") else text, progress)

    def refresh_frame_details(self):
        # The camera timer stops on pause. Show the last displayed frame's
        # details immediately there and when the snapshot flash fires.
        if self.subscribed:
            self.canvas.next_caption_ns = self.next_focus_ns = 0
            self.frame()

    def frame(self):
        p = self.panel
        if p.full_frame is None or p.photo_mode:
            return
        now = time.monotonic_ns()
        self.canvas.show_caption(p.frame_number, p.arrival_ns, now)
        self._overlay()
        if now >= self.next_focus_ns:
            self.next_focus_ns = now + 150_000_000
            self.focus_value.setText(f"{p.sharpness:.3f}")
            self.large_focus.setText(self.focus_value.text())
        if self.canvas.image is not p.full_frame:
            self.canvas.image = p.full_frame
            self.focus.setValue(round(1000 * p.sharpness))
            self.canvas.update()

    def crosshair(self, checked):
        self.canvas.cross = checked
        self.canvas.update()

    def change_pin(self, checked):
        # QWidget.setWindowFlag hides and recreates the top-level widget.
        # Update the existing native window, then mirror the hint in QWidget
        # without asking the platform to apply it a second time.
        rect, focus = self.geometry(), self.focusWidget()
        hint = Qt.WindowStaysOnTopHint
        flags = self.windowFlags()
        handle = self.windowHandle()
        if handle is None:
            self.pin.setChecked(bool(flags & hint))
            log.info("Microscope view On top requested=%s actual=n/a", checked)
            return
        self.changing_pin = True
        try:
            handle.setFlag(hint, checked)
            self.overrideWindowFlags(flags | hint if checked else flags & ~hint)
            if self.isHidden():  # Some window managers remap after a flag change.
                self.show()
            if self.geometry() != rect:
                self.setGeometry(rect)
            if not self.isActiveWindow():
                self.activateWindow()
            if focus:
                focus.setFocus()
        finally:
            self.changing_pin = False

        handle = self.windowHandle()
        log.info("Microscope view On top requested=%s actual=%s",
                 checked, bool(handle.flags() & hint) if handle else "n/a")

    def event(self, event):
        if event.type() == QEvent.DevicePixelRatioChange and getattr(self, "compact", False):
            for key in ("i", "r"):
                self.readings[key][0].set_compact(True)
        # Activation is asynchronous. A key already routed to this window
        # during that handover belongs here even if Qt still reports the
        # previous active window. Normally the application action handles F8.
        if (event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress)
                and event.key() == Qt.Key_F8 and not event.modifiers()
                and self.isVisible() and not self.isMinimized() and not self.isActiveWindow()
                and QApplication.activeModalWidget() is None):
            event.accept()
            if event.type() == QEvent.KeyPress:
                self.close_view("F8")
            return True
        # Qt blocks input across top-level windows for application-modal
        # dialogs. Drop only the native hint until the last blocker goes away.
        if event.type() in (QEvent.WindowBlocked, QEvent.WindowUnblocked):
            if self.windowHandle() and self.pin.isChecked():
                self.changing_pin = True
                try:
                    self.windowHandle().setFlag(Qt.WindowStaysOnTopHint, event.type() == QEvent.WindowUnblocked)
                finally:
                    self.changing_pin = False
        return super().event(event)

    def source_changed(self, direct):
        if not direct:
            self.close_view("NIS")

    def open_view(self):
        if self.isMinimized():
            self.showNormal()
        if not self.isVisible():
            screen = self.main.screen() or self.screen()
            if screen is None:
                log.info("Microscope view cannot open without a screen")
                return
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
        screen = self.screen()
        log.info("Microscope view opened geometry=%s screen=%s On top=%s",
                 self.geometry().getRect(), screen.name() if screen else "n/a", self.pin.isChecked())

    def showEvent(self, event):
        self.close_reason = None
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
        if not self.close_reason and not self.changing_pin:
            log.info("Microscope view hidden by system")
        if self.subscribed and not self.changing_pin:
            self.subscribed = False
            for signal, callback in self.subscriptions:
                signal.disconnect(callback)
            for key, value in (("rect", self.geometry()), ("screen", str(self.display)),
                               ("zoom", self.canvas.zoom), ("compact", self.compact)):
                self.settings.setValue(KEY + key, value)
            self.panel.pause_drawing()
        super().hideEvent(event)

    def close_view(self, reason):
        if self.isVisible():
            self.close_reason = reason
            self.close()

    def closeEvent(self, event):
        self.close_reason = self.close_reason or "window button"
        log.info("Microscope view closed (%s)", self.close_reason)
        if (self.isVisible() and self.close_reason != "main window closing"
                and self.main.isVisible() and not self.main.isMinimized()):
            self.main.activateWindow()
        super().closeEvent(event)
