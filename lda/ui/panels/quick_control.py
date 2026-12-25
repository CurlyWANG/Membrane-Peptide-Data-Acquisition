"""Quick Control: adaptive panels that build ordinary Protocol objects.

Every panel runs through the same Protocol Engine as the Protocol Builder. Selecting values
never outputs anything; only Apply / ±Step / Return / Run do, and only while the output is armed.
"""
from __future__ import annotations

from collections import deque
import json

import numpy as np

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QGridLayout, QHBoxLayout, QLabel, QListWidget, QMenu, QPushButton, QRadioButton,
                               QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ...core.workstation import WorkstationError
from ...protocols.models import END_BEHAVIORS, SEGMENT_LABELS, cycling, function_wave, iv_sweep
from ...protocols.waveform_generator import render_segment, segment_samples
from ..theme import icon, shape_icon
from ..widgets.common import Card, ComboBox, OutputValueLabel, StateButton, file_label, ispin, mini_plot, spin
from ..widgets.cycle_levels import CycleLevelsEditor, CycleLevelsTable, follow_library


class QuickPanel(Card):
    key = ""
    title_text = ""
    trial_default = ""
    numeric_fields = ()
    choices = ()
    toggles = ()

    def __init__(self, qc):
        super().__init__(self.title_text, margins=(8, 5, 8, 6), spacing=4)
        self.qc, self.ws, self.theme = qc, qc.ws, qc.theme
        self.trial_override = self.trial_default
        self.units = []
        self.channel = ComboBox()
        self.channel.currentIndexChanged.connect(self._channel_changed)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(4)
        self.grid.setVerticalSpacing(4)
        self.grid.setColumnStretch(1, 1)
        self.channel.setAccessibleName("Output channel")
        self.channel.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.channel.setMinimumContentsLength(10)
        self._hl.addWidget(self.channel)
        self.body.addLayout(self.grid)
        self.msg = QLabel("", objectName="errorText")
        self.msg.setWordWrap(True)
        self.msg.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.msg.hide()
        self.add_tool(icon("gear", self.theme["muted"]), "Panel options", self.options)
        self.run_b = None
        self.record = None

    # ---- layout helpers -----------------------------------------------------
    def row(self, r, label, widget, unit=None, col=0, span=1):
        if label:
            self.grid.addWidget(QLabel(label), r, col * 3)
        self.grid.addWidget(widget, r, col * 3 + 1, 1, span)
        if unit is not None:
            u = QLabel(unit, objectName="muted")
            self.grid.addWidget(u, r, col * 3 + 2)
            if unit == "@":
                self.units.append(u)
        return widget

    def add_preview(self):
        import pyqtgraph as pg
        t = self.theme
        self.plot = mini_plot(t, 130, 66)
        self.plot.setObjectName("preview")
        self.plot.setMinimumWidth(0)
        self.plot.setMaximumWidth(16777215)
        self.plot.setMinimumHeight(56)
        self.plot.setMaximumHeight(16777215)
        self.plot.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.plot.setBackground(t["surface_alt"])
        item = self.plot.getPlotItem()
        item.layout.setContentsMargins(2, 6, 8, 2)
        self.plot.showAxis("bottom")
        for name in ("left", "bottom"):
            axis = self.plot.getAxis(name)
            axis.setStyle(tickLength=0, tickTextOffset=4)
            axis.setTextPen(t["muted"])
            axis.setPen(pg.mkPen(t["surface_alt"]))
        self.plot.getAxis("bottom").setHeight(14)
        self.plot.getAxis("left").setWidth(34)
        self.plot.getAxis("bottom").setTickFont(self.plot.getAxis("left").style["tickFont"])
        pen = pg.mkPen(t["accent"], width=1.6)
        pen.setCosmetic(True)
        self.plot.curve.setPen(pen)
        zero = pg.InfiniteLine(pos=0, angle=0, movable=False,
                               pen=pg.mkPen(t["border_strong"], width=1, style=Qt.DashLine))
        zero.setZValue(-5)
        self.plot.addItem(zero)
        self.body.addWidget(self.plot, 1)

    def finish(self, run_text="Run", record=True):
        actions = QHBoxLayout()
        if not hasattr(self, "plot"):
            self.body.addStretch(1)
        if record:
            self.record = QCheckBox("Save")
            self.record.setChecked(True)
            self.record.setToolTip("Save the inputs for exactly the protocol's duration. Does not change the "
                                   "output. If a manual recording runs, the protocol is marked inside it instead.")
            actions.addWidget(self.record)
            self.next_file = QLabel(objectName="faint")
            self.next_file.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            actions.addWidget(self.next_file, 1)
        if run_text:
            self.run_b = StateButton("Run + Save", labels=("Run (no file)",), objectName="run")
            self.record.toggled.connect(lambda on: self.run_b.setText("Run + Save" if on else "Run (no file)"))
            self.run_b.setIcon(icon("play", self.theme["ok"]))
            self.run_b.clicked.connect(self.run)
            actions.addStretch(1)
            actions.addWidget(self.run_b)
        if record or run_text:
            self.body.addLayout(actions)
        self.body.addWidget(self.msg)

    def configure(self, profile):
        self.channel.blockSignals(True)
        self.channel.clear()
        for c in profile.outputs():
            name = "Cmd" if c.id == profile.amplifier.command_channel else c.name
            self.channel.addItem(f"{c.physical.upper()} · {name}", c.id)
            self.channel.setItemData(self.channel.count() - 1, f"{c.name} ({c.unit})", Qt.ToolTipRole)
        self.channel.setCurrentIndex(max(0, self.channel.findData(profile.amplifier.command_channel)))
        self.channel.blockSignals(False)
        self._channel_changed()

    @property
    def channel_id(self) -> str:
        return self.channel.currentData() or ""

    @property
    def unit(self) -> str:
        c = self.ws.profile.channel(self.channel_id)
        return c.unit if c else ""

    def _channel_changed(self, *_):
        for u in self.units:
            u.setText(self.unit)
        self.changed()

    def changed(self):
        pass

    def flash(self, text):
        self.msg.setText(text)
        self.msg.setVisible(bool(text))

    def run_protocol(self, p):
        p.record = bool(self.record and self.record.isChecked())
        p.trial_type = self.trial_override or self.ws.trial_type
        try:
            self.ws.run_protocol(p)
            self.flash("")
        except (WorkstationError, ValueError) as exc:
            self.flash(str(exc))

    def run(self):
        try:
            self.run_protocol(self.build())
        except ValueError as exc:
            self.flash(str(exc))

    def build(self):
        raise NotImplementedError

    def update_state(self, armed: bool, active: bool):
        if self.run_b is not None:
            self.run_b.setEnabled(armed and not active)
            self.run_b.setToolTip("" if armed else "Start monitoring and arm the output first")

    # ---- options ------------------------------------------------------------
    def extra_options(self, form):
        return {}

    def apply_options(self, widgets):
        pass

    def options_valid(self, widgets):
        return True

    def layout_options(self, dialog, trial, buttons, save_default):
        form = QFormLayout(dialog)
        if self.record is not None:
            form.addRow("Save recordings as", trial)
        widgets = self.extra_options(form)
        buttons.addButton(save_default, QDialogButtonBox.ActionRole)
        form.addRow(buttons)
        return widgets

    def options(self):
        dlg = QDialog(self)
        dlg.setWindowTitle(f"{self.title_text} options")
        trial = ComboBox()
        trial.addItem("Same as session (Trial Type)", "")
        for t in self.ws.experiment.trial_types:
            trial.addItem(t, t)
        if self.trial_override and trial.findData(self.trial_override) < 0:
            trial.addItem(self.trial_override, self.trial_override)
        trial.setCurrentIndex(max(0, trial.findData(self.trial_override)))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        save_default = QPushButton("Set as default")
        widgets = self.layout_options(dlg, trial, bb, save_default)

        def finish(result):
            if self.options_valid(widgets):
                dlg.done(result)

        bb.accepted.connect(lambda: finish(QDialog.Accepted))
        bb.rejected.connect(dlg.reject)
        save_default.setToolTip("Use this panel’s current values at the next launch")
        save_default.clicked.connect(lambda: finish(2))
        result = dlg.exec()
        if result:
            self.trial_override = trial.currentData() or ""
            self.apply_options(widgets)
            self.changed()
            if result == 2:
                settings = self.qc.settings
                settings.setValue(f"quick/defaults/{self.key}", json.dumps(self.state()))
                settings.sync()
                if settings.status() != settings.Status.NoError:
                    self.flash("Could not save this panel’s default settings.")
        dlg.deleteLater()

    def state(self) -> dict:
        state = {"trial_override": self.trial_override, "channel": self.channel_id}
        for key in self.numeric_fields:
            state[key] = getattr(self, key).value()
        for key in self.choices:
            state[key] = getattr(self, key).currentText()
        for key in self.toggles:
            state[key] = getattr(self, key).isChecked()
        if self.record is not None:
            state["record"] = self.record.isChecked()
        return state

    def restore(self, d: dict):
        self.trial_override = d.get("trial_override", self.trial_override)
        for key in self.numeric_fields:
            if key in d:
                widget = getattr(self, key)
                with QSignalBlocker(widget):
                    widget.setValue(d[key])
        for key in self.choices:
            widget = getattr(self, key)
            with QSignalBlocker(widget):
                widget.setCurrentText(d.get(key, widget.currentText()))
        for key in self.toggles:
            if d.get(key):
                getattr(self, key).setChecked(True)
        index = self.channel.findData(d.get("channel"))
        if index >= 0:
            self.channel.setCurrentIndex(index)
        if self.record is not None and "record" in d:
            self.record.setChecked(d["record"])


def _value_ticks(plot, values):
    """Label only the lowest and highest level (and 0 between them): enough to read a preview."""
    vals = np.asarray(values, dtype=float)
    vals = vals[np.isfinite(vals)]
    if not vals.size:
        return
    lo, hi = float(vals.min()), float(vals.max())
    ticks = [(lo, f"{lo:.3g}"), (hi, f"{hi:.3g}")]
    if lo < 0 < hi and min(abs(lo), abs(hi)) > 0.12 * (hi - lo):
        ticks.append((0.0, "0"))
    plot.getAxis("left").setTicks([sorted(set(ticks)), []])
    pad = 0.12 * ((hi - lo) or max(abs(hi), 1.0))
    plot.setYRange(lo - pad, hi + pad, padding=0)


def _preview(plot, protocol, rate, end_value=None):
    """Plot segment endpoints or sampled oscillator values at their actual sample times."""
    times, values = [], []
    offset = 0
    for segment in protocol.segments:
        length = segment_samples(segment, rate)
        if length == 0:
            continue
        count = 2 if segment.type in ("hold", "ramp") else 400
        indices = np.linspace(0, length - 1, min(length, count), dtype=np.int64)
        times.extend((indices + offset) / rate)
        values.extend(render_segment(segment, indices, length, rate))
        offset += length
    if end_value is not None:
        times.append(offset / rate)
        values.append(end_value)
    plot.curve.setData(times, values)
    _value_ticks(plot, values)
    if offset:
        seconds = offset / rate
        plot.getAxis("bottom").setTicks([[(0, "0"), (seconds, f"{seconds:.3g} s")]])
    return offset / rate


# ---------------------------------------------------------------------------
class ManualBiasPanel(QuickPanel):
    numeric_fields = ("target", "step", "ret")
    key, title_text = "bias", "Manual Bias"
    max_history_seconds = 600

    def __init__(self, qc):
        super().__init__(qc)
        self.samples = deque()
        self.history_key = None
        self.target = spin(0.0, decimals=1, width=66)
        self.target.setAccessibleName("Command voltage")
        self.target.lineEdit().returnPressed.connect(self.apply)
        self.target.valueChanged.connect(self._mark_target)
        self.dec, self.inc = QPushButton("− Step"), QPushButton("+ Step")
        self.apply_b = QPushButton("Apply", objectName="primary")
        self.dec.clicked.connect(lambda: self.nudge(-1))
        self.inc.clicked.connect(lambda: self.nudge(1))
        self.apply_b.clicked.connect(self.apply)
        self.row(0, "", self.target, "@")
        self.grid.addWidget(self.dec, 0, 0)
        self.grid.addWidget(self.inc, 0, 3)
        self.step = self.row(1, "Step size", spin(50.0, lo=0, decimals=1, width=66), "@")
        self.step.valueChanged.connect(self._step_tips)
        self.ret = self.row(2, "Return to", spin(0.0, decimals=1, width=66), "@")
        self.ret_b = QPushButton("Return")
        self.ret.valueChanged.connect(self._ret_label)
        self.ret_b.clicked.connect(lambda: self.set_output(self.ret.value()))
        self.grid.addWidget(self.ret_b, 2, 3)
        presets = QHBoxLayout()
        presets.addWidget(QLabel("Presets", objectName="muted"))
        for value in (0, 10, 20, 50, 100):
            button = QToolButton(text=str(value), objectName="chip")
            button.setToolTip(f"Set the command field to {value}. Click Apply to output.")
            button.clicked.connect(lambda checked=False, level=value: self.target.setValue(level))
            presets.addWidget(button)
        self.body.addLayout(presets)
        self.add_preview()
        self.set_history_window(60)
        self.plot.setToolTip("Command at each display refresh, in channel units")
        footer = QHBoxLayout()
        self.output_now = OutputValueLabel(objectName="muted")
        footer.addWidget(self.output_now, 1)
        footer.addWidget(self.apply_b)
        self.body.addLayout(footer)
        self.body.addWidget(self.msg)

    def extra_options(self, form):
        duration = ispin(self.history_seconds, 1, self.max_history_seconds, "s")
        form.addRow("Command history window", duration)
        return {"history_seconds": duration}

    def apply_options(self, widgets):
        self.set_history_window(widgets["history_seconds"].value())

    def state(self):
        return {**super().state(), "history_seconds": self.history_seconds}

    def restore(self, settings):
        super().restore(settings)
        self.set_history_window(settings.get("history_seconds", 60))

    def set_history_window(self, seconds):
        self.history_seconds = max(1, min(int(seconds), self.max_history_seconds))
        span = self.history_seconds
        self.plot.setXRange(-span, 0, padding=0)
        self.plot.getAxis("bottom").setTicks([[(-span, f"−{span} s"), (0, "now")]])
        self.plot.setTitle(f"Command · last {span} s", color=self.theme["muted"], size="8pt")
        self._draw_history()

    def _draw_history(self):
        if self.samples:
            points = np.asarray(self.samples)
            now = points[-1, 0]
            start = points[:, 0].searchsorted(now - self.history_seconds)
            visible = points[start:]
            self.plot.curve.setData(visible[:, 0] - now, visible[:, 1], connect="finite")
            _value_ticks(self.plot, visible[:, 1])

    def _ret_label(self, v):
        self.ret_b.setToolTip(f"Return to {v:g} {self.unit}")

    def changed(self):
        c = self.ws.profile.channel(self.channel_id)
        if c:
            self.output_now.set_range(c.out_min, c.out_max, c.unit, "Output now ")
            self.output_now.setToolTip(self._limits())
            self.setToolTip(f"{self._limits()}. Changes reach the output within {self.ws.profile.ao_lead_ms:g} ms.")
            self._show_output()
        self._ret_label(self.ret.value())

    def _limits(self):
        c = self.ws.profile.channel(self.channel_id)
        return f"Limits {c.out_min:g} … {c.out_max:g} {c.unit}"

    def _show_output(self):
        value = self.ws.output_value(self.channel_id)
        if value is None:
            value = self.ws.output.hold_value(self.channel_id)
        self.output_now.setText(f"Output now {value:.1f} {self.unit}")
        self._mark_target()
        self._step_tips()

    def _mark_target(self):
        """Amber until the target is the applied command, to the one decimal that is shown."""
        if not self.ws.profile.channel(self.channel_id):
            return
        pending = abs(self.target.value() - self.ws.output.hold_value(self.channel_id)) >= 0.05
        self.target.setToolTip(("Not applied. Press Apply or Enter.\n" if pending else "") + self._limits())
        if bool(self.target.property("pending")) != pending:
            self.target.setProperty("pending", pending)
            self.target.style().unpolish(self.target)
            self.target.style().polish(self.target)

    def _step_tips(self):
        c = self.ws.profile.channel(self.channel_id)
        if not c:
            return
        start = self.ws.output.hold_value(self.channel_id)
        for button, sign, name in ((self.dec, -1, "− Step"), (self.inc, 1, "+ Step")):
            end = start + sign * self.step.value()
            outside = "" if c.out_min <= end <= c.out_max else " (outside limits)"
            button.setToolTip(f"{name}: {start:.1f} → {end:.1f} {c.unit}{outside}")

    def set_output(self, v) -> None:
        try:
            self.ws.set_output(self.channel_id, v)
            self.target.setValue(v)
            self.flash("")
        except WorkstationError as exc:
            self.flash(str(exc))

    def apply(self):
        self.set_output(self.target.value())

    def nudge(self, sign):
        v = round(self.ws.output.hold_value(self.channel_id) + sign * self.step.value(), 6)
        self.set_output(v)

    def update_state(self, armed, active):
        key = (self.channel_id, self.ws.output.history, self.ws.profile.sample_rate)
        now = self.ws.sample_index / self.ws.profile.sample_rate
        if key != self.history_key or not self.ws.monitoring or (self.samples and now < self.samples[-1][0]):
            self.samples.clear()
            self.plot.curve.clear()
        self.history_key = key
        if self.ws.monitoring and (not self.samples or now > self.samples[-1][0]):
            value = self.ws.output_value(self.channel_id)
            self.samples.append((now, np.nan if value is None else value))
            while self.samples and self.samples[0][0] < now - self.max_history_seconds:
                self.samples.popleft()
            self._draw_history()
        self._show_output()
        busy = active and self.ws.protocols.run.protocol.output_channel == self.channel_id
        for w in (self.dec, self.apply_b, self.inc, self.ret_b):
            w.setEnabled(armed and not busy)


# ---------------------------------------------------------------------------
class IVPanel(QuickPanel):
    numeric_fields = ("start", "end", "rate", "dur", "ret")
    toggles = ("by_rate", "by_dur")
    key, title_text, trial_default = "iv", "I–V Sweep", "IV"

    def __init__(self, qc):
        super().__init__(qc)
        self.direction = ComboBox()
        self.direction.addItems(["Start → End", "Start → End, then return"])
        self.hold_input = self.row(1, "Hold start", spin(0, lo=0, hi=3600, decimals=3, width=68), "s", col=1)
        self.grid.addWidget(self.direction, 3, 3, 1, 3)
        self.direction.currentIndexChanged.connect(self.changed)
        self.hold_input.valueChanged.connect(self.changed)
        self.start = self.row(0, "Start", spin(-50.0, decimals=1, width=78), "@")
        self.end = self.row(1, "End", spin(50.0, decimals=1, width=78), "@")
        self.by_rate = QRadioButton("Rate")
        self.by_dur = QRadioButton("Duration")
        self.by_rate.setChecked(True)
        g = QButtonGroup(self)
        g.addButton(self.by_rate)
        g.addButton(self.by_dur)
        self.rate = spin(50.0, lo=0.001, hi=1e6, decimals=1, width=78)
        self.dur = spin(2.0, lo=0.001, hi=86400, decimals=2, width=78)
        self.rate_unit = QLabel("mV/s", objectName="muted")
        self.grid.addWidget(self.by_rate, 2, 0)
        self.grid.addWidget(self.rate, 2, 1)
        self.grid.addWidget(self.rate_unit, 2, 2)
        self.grid.addWidget(self.by_dur, 3, 0)
        self.grid.addWidget(self.dur, 3, 1)
        self.grid.addWidget(QLabel("s", objectName="muted"), 3, 2)
        self.ret = self.row(0, "Return", spin(0.0, decimals=1, width=68), "@", col=1)
        self.add_preview()
        for w in (self.start, self.end, self.rate, self.dur, self.ret):
            w.valueChanged.connect(self.changed)
        for b in (self.by_rate, self.by_dur):
            b.toggled.connect(self.changed)
        self.finish()

    @property
    def round_trip(self):
        return self.direction.currentIndex() == 1

    @round_trip.setter
    def round_trip(self, value):
        self.direction.setCurrentIndex(int(bool(value)))

    @property
    def hold(self):
        return self.hold_input.value()

    @hold.setter
    def hold(self, value):
        self.hold_input.setValue(value)

    def duration(self):
        if self.by_rate.isChecked():
            return abs(self.end.value() - self.start.value()) / self.rate.value()
        return self.dur.value()

    def build(self):
        return iv_sweep(self.channel_id, self.start.value(), self.end.value(), max(self.duration(), 1e-4),
                        self.ret.value(), round_trip=self.round_trip, hold_at_start=self.hold)

    def changed(self):
        self.rate_unit.setText(f"{self.unit}/s")
        try:
            p = self.build()
            _preview(self.plot, p, self.ws.profile.sample_rate, p.end_value)
        except Exception:
            pass

    def extra_options(self, f):
        rt = QCheckBox("Round trip (start → end → start)")
        rt.setChecked(self.round_trip)
        hold = spin(self.hold, lo=0, hi=3600, decimals=3, suffix="s")
        f.addRow("Direction", rt)
        f.addRow("Hold at start", hold)
        return {"rt": rt, "hold": hold}

    def apply_options(self, w):
        self.round_trip, self.hold = w["rt"].isChecked(), w["hold"].value()

    def state(self):
        return {**super().state(), "round_trip": self.round_trip, "hold": self.hold}

    def restore(self, d):
        super().restore(d)
        self.round_trip, self.hold = bool(d.get("round_trip", False)), float(d.get("hold", 0.0))


# ---------------------------------------------------------------------------
class StepPanel(QuickPanel):
    numeric_fields = ("start", "end", "inc", "dur", "ret")
    choices = ("mode",)
    toggles = ("pulse", "ramp", "ladder")
    key, title_text, trial_default = "step", "EP Step / Sweep", "EP"

    def __init__(self, qc):
        super().__init__(qc)
        sw = self.ws.sweep.settings
        self.last_index = None
        self.grid.setColumnStretch(4, 1)
        self.start = self.row(0, "Start", spin(sw.start, decimals=1, width=72), "@")
        self.end = self.row(0, "End", spin(sw.end, decimals=1, width=72), "@", col=1)
        self.inc = self.row(1, "Increment", spin(sw.increment, lo=0.001, decimals=1, width=72), "@")
        self.dur = self.row(1, "Duration", spin(sw.duration, lo=0.0001, hi=86400, decimals=2, width=72), "s", col=1)
        self.ret = self.row(2, "Return", spin(sw.return_value, decimals=1, width=72), "@")
        shape = QWidget()
        sl = QHBoxLayout(shape)
        sl.setContentsMargins(0, 0, 0, 0)
        self.pulse = QRadioButton("Pulse")
        self.ramp = QRadioButton("Ramp")
        self.ladder = QRadioButton("Step")
        self.ladder.setToolTip("Hold each level for Duration, then step directly to the next level.")
        self.pulse.setChecked(sw.shape != "ramp")
        self.ramp.setChecked(sw.shape == "ramp")
        self.shape_img = QLabel()
        for w in (self.pulse, self.ramp, self.ladder):
            sl.addWidget(w)
        sl.addWidget(self.shape_img)
        sl.addStretch(1)
        self.grid.addWidget(QLabel("Shape"), 3, 0)
        self.grid.addWidget(shape, 3, 1, 1, 5)
        self.mode = ComboBox()
        self.mode.addItems(["Manual", "Automatic"])
        self.mode.setToolTip("Manual: you choose when each trial runs. Automatic: runs the remaining trials "
                             "with the interval set in the panel options.")
        self.grid.addWidget(QLabel("Mode"), 2, 3)
        self.grid.addWidget(self.mode, 2, 4, 1, 2)
        for w in (self.start, self.end, self.inc, self.dur, self.ret):
            w.valueChanged.connect(self.changed)
        for w in (self.pulse, self.ramp, self.ladder):
            w.toggled.connect(self.changed)
        self.mode.currentIndexChanged.connect(self.changed)
        self.add_preview()
        self.finish(run_text=None)
        self.status = QLabel("", objectName="trialStatus")
        self.status.setAlignment(Qt.AlignCenter)
        self.body.insertWidget(self.body.indexOf(self.plot), self.status)
        btns = QHBoxLayout()
        btns.setSpacing(4)
        self.prev_b = QPushButton("Prev")
        self.prev_b.setIcon(icon("prev", self.theme["text"]))
        self.run_b = StateButton("Run Trial", labels=("Run All", "Run Steps"), objectName="run")
        self.run_b.setIcon(icon("play", self.theme["ok"]))
        self.next_b = QPushButton("Next")
        self.next_b.setIcon(icon("next", self.theme["text"]))
        self.next_b.setLayoutDirection(Qt.RightToLeft)
        self.rep_b = QPushButton("Repeat")
        self.rep_b.setIcon(icon("repeat", self.theme["text"]))
        self.rep_b.setToolTip("Run the last executed trial again")
        self.prev_b.clicked.connect(lambda: self._move(-1))
        self.next_b.clicked.connect(lambda: self._move(1))
        self.run_b.clicked.connect(self.run)
        self.rep_b.clicked.connect(self.repeat)
        for button in (self.prev_b, self.next_b, self.rep_b):
            button.setToolTip(button.toolTip() or button.text())
            button.setAccessibleName(button.text())
            button.setText("")
        for b in (self.prev_b, self.next_b, self.rep_b):
            btns.addWidget(b)
        btns.addSpacing(4)
        btns.addWidget(self.record)
        btns.addWidget(self.next_file, 1)
        btns.addWidget(self.run_b)
        self.body.insertLayout(self.body.count() - 1, btns)
        self.changed()

    def changed(self):
        s = self.ws.sweep.settings
        s.start, s.end, s.increment = self.start.value(), self.end.value(), self.inc.value()
        s.duration, s.return_value = self.dur.value(), self.ret.value()
        s.shape = "ramp" if self.ramp.isChecked() else "pulse"
        ladder = self.ladder.isChecked()
        self.shape_img.setPixmap(shape_icon("step" if ladder else s.shape, self.theme["accent"]))
        self.run_b.setText("Run All" if self.mode.currentIndex() == 1 else "Run Trial")
        if ladder:
            self.run_b.setText("Run Steps")
        self.mode.setEnabled(not ladder and not self.ws.sweep_auto_running)
        self.update_trial()

    def update_trial(self):
        sw = self.ws.sweep
        state = (sw.index, sw.settings.start, sw.settings.end, sw.settings.increment, sw.settings.duration,
                 sw.settings.return_value, sw.settings.shape, self.ladder.isChecked(), self.ws.profile.sample_rate)
        try:
            if getattr(self, "_preview_key", None) != state:
                protocol = sw.staircase(self.channel_id) if self.ladder.isChecked() else sw.protocol(self.channel_id)
                _preview(self.plot, protocol, self.ws.profile.sample_rate, sw.settings.return_value)
                self._preview_key = state
            if self.ladder.isChecked():
                count = len(sw.staircase_levels)
                self.status.setText(f"{count} levels · {sw.settings.duration:g} s each · "
                                    f"{count * sw.settings.duration:g} s total")
                self.prev_b.setEnabled(False)
                self.next_b.setEnabled(False)
                self.rep_b.setEnabled(False)
                return
            vals = sw.values
            sw.clamp()
            self.status.setText(f"Trial {sw.index + 1} / {len(vals)} · {sw.current_value:g} {self.unit}"
                                + (" · done" if sw.index in sw.completed else ""))
            self.prev_b.setEnabled(sw.index > 0)
            self.next_b.setEnabled(sw.index < len(vals) - 1)
        except ValueError as exc:
            self.status.setText(str(exc))

    def _move(self, d):
        self.ws.sweep.next() if d > 0 else self.ws.sweep.previous()
        self.update_trial()

    def state(self):
        return {**super().state(), "interval": self.ws.sweep.settings.interval}

    def restore(self, d):
        super().restore(d)
        self.ws.sweep.settings.interval = d.get("interval", self.ws.sweep.settings.interval)

    def _settings_common(self):
        s = self.ws.sweep.settings
        s.record = bool(self.record.isChecked())
        s.trial_type = self.trial_override or self.ws.trial_type

    def run(self):
        self.changed()
        self._settings_common()
        try:
            if self.ladder.isChecked():
                self.ws.run_protocol(self.ws.sweep.staircase(self.channel_id))
                self.flash("")
                return
            if self.mode.currentIndex() == 1:
                self.ws.start_sweep_auto(self.channel_id)
            else:
                self.ws.run_sweep_current(self.channel_id)
            self.last_index = self.ws.sweep.index
            self.flash("")
        except (WorkstationError, ValueError) as exc:
            self.flash(str(exc))

    def repeat(self):
        if self.last_index is not None:
            self.ws.sweep.index = self.last_index
        self.mode.setCurrentIndex(0)
        self.run()

    def update_state(self, armed, active):
        auto = self.ws.sweep_auto_running
        ok = armed and not active and not auto
        self.run_b.setEnabled(ok)
        self.rep_b.setEnabled(ok and self.last_index is not None)
        # While an automatic sweep runs, its sequence is frozen: no editing, no Prev/Next.
        for w in (self.start, self.end, self.inc, self.dur, self.ret, self.pulse, self.ramp, self.ladder, self.channel):
            w.setEnabled(not auto)
        self.mode.setEnabled(not auto and not self.ladder.isChecked())
        self.update_trial()
        if auto:
            self.prev_b.setEnabled(False)
            self.next_b.setEnabled(False)

    def extra_options(self, f):
        iv = spin(self.ws.sweep.settings.interval, lo=0, hi=3600, decimals=2, suffix="s")
        f.addRow("Interval between trials (Automatic)", iv)
        reset = QPushButton("Restart at the first trial")
        reset.clicked.connect(lambda: (self.ws.sweep.reset(), self.update_trial()))
        f.addRow("", reset)
        return {"iv": iv}

    def apply_options(self, w):
        self.ws.sweep.settings.interval = w["iv"].value()


# ---------------------------------------------------------------------------
class FunctionPanel(QuickPanel):
    numeric_fields = ("amp", "offset", "freq", "dur", "cycles", "duty")
    choices = ("shape",)
    key, title_text = "function", "Function Generator"

    def __init__(self, qc):
        super().__init__(qc)
        self.phase_input = self.row(3, "Phase", spin(0, lo=-360, hi=360, decimals=1, width=68), "°")
        self.shape = ComboBox()
        for k in ("sine", "square", "triangle", "sawtooth", "pulse"):
            self.shape.addItem(SEGMENT_LABELS[k], k)
        self.row(0, "Wave", self.shape)
        self.amp_lbl = QLabel("Peak amp.")
        self.grid.addWidget(self.amp_lbl, 1, 0)
        self.amp = spin(100.0, lo=0, decimals=1, width=78)
        self.grid.addWidget(self.amp, 1, 1)
        u = QLabel("", objectName="muted")
        self.units.append(u)
        self.grid.addWidget(u, 1, 2)
        self.offset = self.row(1, "Offset", spin(0.0, decimals=1, width=68), "@", col=1)
        self.freq = self.row(0, "Freq.", spin(17.0, lo=0.0001, hi=1e6, decimals=2, width=68), "Hz", col=1)
        self.dur = self.row(2, "Duration", spin(10.0, lo=0.0001, hi=86400, decimals=2, width=78), "s")
        self.cycles = self.row(2, "Cycles", spin(170.0, lo=0.01, hi=1e9, decimals=2, width=68), "", col=1)
        self.duty_lbl = QLabel("Duty Cycle")
        self.duty = spin(50.0, lo=0, hi=100, decimals=1, width=78)
        self.duty_unit = QLabel("%", objectName="muted")
        self.grid.addWidget(self.duty_lbl, 3, 3)
        self.grid.addWidget(self.duty, 3, 4)
        self.grid.addWidget(self.duty_unit, 3, 5)
        self.add_preview()
        self.shape.currentIndexChanged.connect(self.changed)
        for w in (self.amp, self.offset, self.duty, self.phase_input):
            w.valueChanged.connect(self.changed)
        self.freq.valueChanged.connect(self._from_duration)
        self.dur.valueChanged.connect(self._from_duration)
        self.cycles.valueChanged.connect(self._from_cycles)
        self.finish()

    @property
    def phase(self):
        return self.phase_input.value()

    @phase.setter
    def phase(self, value):
        self.phase_input.setValue(value)

    def state(self):
        return {**super().state(), "phase": self.phase}

    def restore(self, d):
        super().restore(d)
        self.phase = d.get("phase", self.phase)

    def _from_duration(self, *_):
        self.cycles.blockSignals(True)
        self.cycles.setValue(self.freq.value() * self.dur.value())
        self.cycles.blockSignals(False)
        self.changed()

    def _from_cycles(self, *_):
        self.dur.blockSignals(True)
        self.dur.setValue(self.cycles.value() / self.freq.value())
        self.dur.blockSignals(False)
        self.changed()

    def build(self):
        return function_wave(self.channel_id, self.shape.currentData(), self.freq.value(), self.amp.value(),
                             self.offset.value(), self.phase, self.duty.value(), self.dur.value())

    def changed(self):
        s = self.shape.currentData()
        sq = s in ("square", "pulse")
        for w in (self.duty, self.duty_lbl, self.duty_unit):
            w.setEnabled(sq)
        self.amp_lbl.setText("Pulse Height" if s == "pulse" else "Peak amp.")
        self.amp.setToolTip("" if s == "pulse" else f"Peak-to-peak = {2 * self.amp.value():g} {self.unit}")
        try:
            p = self.build()
            for seg in p.segments:          # preview two periods, not the whole duration
                seg.params["duration"] = min(seg.p("duration"), 2.0 / max(seg.p("frequency"), 1e-6))
            _preview(self.plot, p, self.ws.profile.sample_rate)
        except Exception:
            pass

    def extra_options(self, f):
        ph = spin(self.phase, lo=-360, hi=360, decimals=1, suffix="°")
        f.addRow("Phase", ph)
        return {"ph": ph}

    def apply_options(self, w):
        self.phase = w["ph"].value()


# ---------------------------------------------------------------------------
class CyclePanel(QuickPanel):
    stored = Signal(str)
    numeric_fields = ("cycles",)
    key, title_text = "cycle", "Voltage Cycling"

    def __init__(self, qc):
        super().__init__(qc)
        self.end_behavior = "zero"
        self.end_value = 0.0
        self.source_protocol = None
        self.table = CycleLevelsTable()
        self.table.setFixedHeight(90)
        self.table.set_levels(((0, 10), (150, 60), (-150, 60), (150, 60), (0, 10)))
        self.grid.addWidget(self.table, 0, 0, 1, 3)
        b = QHBoxLayout()
        add, rem = QPushButton("Add level"), QPushButton("Remove")
        add.clicked.connect(self.table.add_level)
        rem.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()))
        b.addWidget(add)
        b.addWidget(rem)
        self.grid.addLayout(b, 1, 0, 1, 3)
        self.cycles = self.row(2, "Cycles", ispin(1, 1, 100000), "")
        self.add_preview()
        self.table.levelsChanged.connect(self.changed)
        self.cycles.valueChanged.connect(self.changed)
        self.finish()

    def changed(self, *_):
        try:
            protocol = self.build(cycles=1)
            _preview(self.plot, protocol, self.ws.profile.sample_rate)
            self.plot.setToolTip(f"One cycle · {self.cycles.value()} repetitions")
            self.flash("")
        except (ValueError, OverflowError) as exc:
            self.plot.curve.clear()
            self.flash(str(exc))

    def state(self):
        return {**super().state(), "levels": self.table.levels(), "end_behavior": self.end_behavior,
                "end_value": self.end_value}

    def restore(self, d):
        super().restore(d)
        self.end_behavior = d.get("end_behavior", self.end_behavior)
        self.end_value = d.get("end_value", 0.0)
        if "levels" in d:
            self.table.set_levels(d["levels"])

    def build(self, cycles=None):
        levels = self.table.numeric_levels()
        protocol = cycling(self.channel_id, levels, self.cycles.value() if cycles is None else cycles,
                           record=self.record.isChecked(), trial_type=self.trial_override,
                           end_behavior=self.end_behavior, end_value=self.end_value)
        saved = self.source_protocol
        if cycles is None and saved is not None and all(
                getattr(protocol, key) == getattr(saved, key)
                for key in ("segments", "output_channel", "record", "trial_type", "end_behavior", "end_value")):
            return saved.copy()
        return protocol

    def layout_options(self, dlg, trial, buttons, save_default):
        self.table.setFocus()
        editor = CycleLevelsEditor(self)
        if self.table.currentRow() >= 0:
            editor.table.setCurrentCell(self.table.currentRow(), self.table.currentColumn())

        def update_preview():
            summary = self.channel.itemText(self.channel.findData(editor.channel_id))
            try:
                levels = editor.table.numeric_levels()
                protocol = cycling(editor.channel_id, levels, 1)
                seconds = _preview(editor.plot, protocol, self.ws.profile.sample_rate)
                summary += f"   ·   {seconds:g} s per cycle"
            except (ValueError, OverflowError):
                seconds = 0
            if seconds:
                editor.plot.setXRange(-0.025 * seconds, 1.05 * seconds, padding=0)
            editor.plot.setVisible(seconds > 0)
            editor.summary.setText(summary)

        editor.table.levelsChanged.connect(update_preview)
        update_preview()
        end = ComboBox()
        for key, label in END_BEHAVIORS.items():
            end.addItem(label, key)
        end.setCurrentIndex(max(0, end.findData(self.end_behavior)))
        editor.add_settings(trial, end, buttons, save_default)
        # Renames and deletions in the list are written at once, whether the window ends
        # with OK or Cancel, so the card follows them directly.
        editor.saved.renamed.connect(lambda old, new: self._follow_library(old, new))
        editor.saved.deleted.connect(lambda name: self._follow_library(name, None))
        dlg.rejected.connect(editor.saved.finish_rename)
        layout = QHBoxLayout(dlg)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(editor.saved)
        layout.addWidget(editor, 1)
        dlg.setObjectName("cycleOptions")
        dlg.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        screen = self.screen().availableGeometry()
        row_height = editor.table.verticalHeader().defaultSectionSize()
        height = max(610, 280 + row_height * editor.table.rowCount())
        dlg.resize(min(740 + editor.saved.width(), int(screen.width() * 0.90)),
                   min(height, int(screen.height() * 0.93)))
        return {"levels": editor}

    def options_valid(self, widgets):
        editor = widgets["levels"]
        return editor.saved.finish_rename() and editor.valid()

    def _follow_library(self, old, new):
        self.source_protocol = follow_library(self.source_protocol, old, new)

    def apply_options(self, w):
        editor = w["levels"]
        self.end_behavior = editor.end.currentData()
        self.end_value = editor.end_value
        self.source_protocol = editor.source_protocol
        self.channel.setCurrentIndex(self.channel.findData(editor.channel_id))
        self.cycles.setValue(editor.cycles.value())
        self.record.setChecked(editor.record.isChecked())
        self.table.set_levels(editor.table.levels())


PANELS = [ManualBiasPanel, IVPanel, StepPanel, FunctionPanel, CyclePanel]
DEFAULT_VISIBLE = {"bias", "iv", "step", "function"}


class QuickControl(QScrollArea):
    def __init__(self, ws, theme, settings, parent=None):
        super().__init__(parent)
        self.ws, self.theme, self.settings = ws, theme, settings
        self.file_names = {}
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.horizontalScrollBar().setStyleSheet("QScrollBar:horizontal { height: 6px; }")
        inner = QWidget()
        inner.setObjectName("quickPanels")
        self.lay = QGridLayout(inner)
        self.lay.setContentsMargins(5, 5, 5, 5)
        self.lay.setSpacing(5)
        self._layout_key = None
        self._defaults_loaded = False
        self.panels = [cls(self) for cls in PANELS]
        vis = settings.value("quick/visible")
        visible = set(vis.split(",")) if isinstance(vis, str) else DEFAULT_VISIBLE
        widths = dict(bias=260, iv=340, step=400, function=340, cycle=340)
        for p in self.panels:
            p.setMinimumWidth(widths[p.key])
            p.setParent(inner)
            p.setVisible(p.key in visible)
        self.setWidget(inner)
        self.by_key = {p.key: p for p in self.panels}
        self.step = self.by_key["step"]
        self.iv = self.by_key["iv"]
        order = settings.value("quick/order", "", type=str).split(",")
        self.panels.sort(key=lambda panel: order.index(panel.key) if panel.key in order else len(order))
        self.jump_layout = None
        self.jump_buttons = {}
        self.horizontalScrollBar().valueChanged.connect(self._update_jump)
        self._arrange()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "panels"):
            self._arrange()

    def _arrange(self):
        visible = [panel for panel in self.panels if not panel.isHidden()]
        if tuple(visible) == self._layout_key:
            return
        self._layout_key = tuple(visible)
        for panel in self.panels:
            self.lay.removeWidget(panel)
        for i in range(self.lay.columnCount()):
            self.lay.setColumnStretch(i, 0)
        for i, panel in enumerate(visible):
            self.lay.addWidget(panel, 0, i)
            self.lay.setColumnStretch(i, panel.minimumWidth())
        if self.jump_layout is not None:
            for button in self.jump_buttons.values():
                self.jump_layout.removeWidget(button)
                button.hide()
            for i, panel in enumerate(visible):
                button = self.jump_buttons[panel.key]
                self.jump_layout.insertWidget(i, button)
                button.show()
            QTimer.singleShot(0, self._update_jump)

    def add_jump_buttons(self, layout):
        self.jump_layout = layout
        names = {"bias": "Manual", "iv": "I–V", "step": "EP", "function": "Function", "cycle": "Cycling"}
        for panel in self.panels:
            button = QToolButton(text=names[panel.key], objectName="jump", checkable=True)
            button.setAutoExclusive(True)
            button.setToolTip(f"Scroll to {panel.title_text}")
            button.clicked.connect(lambda checked=False, target=panel: self._jump_to(target))
            self.jump_buttons[panel.key] = button
        self._layout_key = None
        self._arrange()

    def _jump_to(self, panel):
        self.ensureWidgetVisible(panel, 0, 0)
        self.jump_buttons[panel.key].setChecked(True)

    def _update_jump(self, *_):
        if not self.jump_buttons:
            return
        scroll = self.horizontalScrollBar()
        left = scroll.value()
        right = left + self.viewport().width()
        visible = [p for p in self.panels if not p.isHidden()]
        if not visible:
            return
        for panel in visible:
            if self.jump_buttons[panel.key].isChecked() and left <= panel.x() and panel.x() + panel.width() <= right:
                return
        if left == scroll.maximum() and left > 0:
            target = visible[-1]
        else:
            def fraction(panel):
                width = max(1, panel.width())
                return max(0, min(right, panel.x() + width) - max(left, panel.x())) / width
            target = max(visible, key=fraction)
        self.jump_buttons[target.key].setChecked(True)

    def edit_order(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Panel order")
        layout = QVBoxLayout(dialog)
        items = QListWidget()
        for panel in self.panels:
            items.addItem(panel.title_text)
            items.item(items.count() - 1).setData(Qt.UserRole, panel.key)
        layout.addWidget(items)
        actions = QHBoxLayout()
        up, down = QPushButton("Move up"), QPushButton("Move down")
        for button in (up, down):
            actions.addWidget(button)
        layout.addLayout(actions)

        def move(delta):
            row = items.currentRow()
            item = items.takeItem(row)
            items.insertItem(row + delta, item)
            items.setCurrentRow(row + delta)

        def selection_changed(row):
            up.setEnabled(row > 0)
            down.setEnabled(0 <= row < items.count() - 1)

        up.clicked.connect(lambda: move(-1))
        down.clicked.connect(lambda: move(1))
        items.currentRowChanged.connect(selection_changed)
        items.setCurrentRow(0)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec():
            keys = [items.item(i).data(Qt.UserRole) for i in range(items.count())]
            self.panels = [self.by_key[key] for key in keys]
            self.settings.setValue("quick/order", ",".join(keys))
            self._arrange()

    def reset_order(self):
        self.panels.sort(key=lambda panel: PANELS.index(type(panel)))
        self.settings.remove("quick/order")
        self._arrange()

    def panels_menu(self, parent) -> QMenu:
        m = QMenu(parent)
        m.aboutToShow.connect(lambda: self.fill_menu(m))
        self.fill_menu(m)
        return m

    def fill_menu(self, m):
        m.clear()
        for p in self.panels:
            a = m.addAction(p.title_text)
            a.setCheckable(True)
            a.setChecked(not p.isHidden())
            a.toggled.connect(lambda on, pp=p: self._toggle(pp, on))
        m.addSeparator()
        m.addAction("Reorder panels…", self.edit_order)
        m.addAction("Restore default order", self.reset_order)

    def _toggle(self, p, on):
        p.setVisible(on)
        self._arrange()
        self.settings.setValue("quick/visible", ",".join(x.key for x in self.panels if not x.isHidden()))

    def configure(self, profile):
        for p in self.panels:
            p.configure(profile)
            if not self._defaults_loaded:
                saved = self.settings.value(f"quick/defaults/{p.key}")
                if saved:
                    try:
                        p.restore(json.loads(saved))
                        p._channel_changed()
                    except (ValueError, TypeError, AttributeError, OverflowError):
                        p.flash("Could not load this panel’s default settings.")
        self._defaults_loaded = True
        self._arrange()

    def update_state(self):
        ws = self.ws
        armed = ws.output.armed and ws.monitoring
        active = ws.protocols.active
        for p in self.panels:
            if not p.isHidden():
                p.update_state(armed, active)
                if p.record is not None:
                    rec = ws.recording.active
                    trial = p.trial_override or ws.trial_type
                    if rec is not None:
                        name = file_label(rec.name)
                    elif p.record.isChecked():
                        if trial not in self.file_names:
                            self.file_names[trial] = ws.next_file_name(trial)
                        name = file_label(self.file_names[trial])
                    else:
                        name = "no file"
                    p.next_file.setText(p.next_file.fontMetrics().elidedText(name, Qt.ElideMiddle, p.next_file.width()))
                    p.next_file.setToolTip(name)
