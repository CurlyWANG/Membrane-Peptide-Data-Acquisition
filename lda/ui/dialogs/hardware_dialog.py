"""Hardware Configuration: device, channels, calibration and amplifier profile."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QTableWidget,
                               QTabWidget, QVBoxLayout, QWidget)

from ...hardware import BACKEND_LABELS, discover
from ...hardware.config import (AXOPATCH_ALPHAS, AXOPATCH_BETAS, AXOPATCH_FILTERS_KHZ, ROLES, TERMINALS,
                                TRACE_COLORS, ChannelConfig, HardwareProfile, TelegraphConfig, TelegraphLine,
                                default_profile, new_id)
from ...hardware.ni_daq import driver_status
from ... import paths
from ..widgets.common import ispin, label, spin

AI_RANGES = [0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0]


class ColorButton(QPushButton):
    def __init__(self, color: str):
        super().__init__()
        self.setObjectName("square")
        self.color = color
        self._paint()
        self.clicked.connect(self._pick)

    def _paint(self):
        self.setStyleSheet(f"background: {self.color}; border: 1px solid rgba(0,0,0,0.2); border-radius: 4px;")

    def _pick(self):
        c = QColorDialog.getColor(QColor(self.color), self, "Trace colour")
        if c.isValid():
            self.color = c.name()
            self._paint()


def _combo(items, current, editable=False):
    c = QComboBox()
    c.setEditable(editable)
    for it in items:
        c.addItem(str(it), it)
    i = c.findData(current)
    if i < 0:
        c.addItem(str(current), current)
        i = c.count() - 1
    c.setCurrentIndex(i)
    return c


def _check(on):
    w = QWidget()
    cb = QCheckBox()
    cb.setChecked(on)
    l = QHBoxLayout(w)
    l.setContentsMargins(0, 0, 0, 0)
    l.setAlignment(Qt.AlignCenter)
    l.addWidget(cb)
    w.cb = cb
    return w


class ChannelTable(QWidget):
    IN_COLS = ["Name", "Physical", "Role", "Unit", "Range ±V", "Terminal", "Scale (unit/V)", "Offset", "Plot",
               "Colour", "Show", "Record"]
    OUT_COLS = ["Name", "Physical", "Role", "Unit", "Scale (unit/V)", "Offset", "Min", "Max", "Safe value",
                "Plot", "Colour", "Show"]

    def __init__(self, direction: str, dialog):
        super().__init__()
        self.direction = direction
        self.dialog = dialog
        self.rows = []
        cols = self.IN_COLS if direction == "input" else self.OUT_COLS
        self.table = QTableWidget(0, len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        widths = ([170, 80, 110, 60, 80, 130, 115, 95, 50, 60, 50, 60] if direction == "input" else
                  [170, 80, 110, 60, 115, 95, 90, 90, 90, 50, 60, 50])
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Interactive)
        for i, wdt in enumerate(widths):
            self.table.setColumnWidth(i, wdt)
        add = QPushButton("Add channel")
        rem = QPushButton("Remove selected")
        add.clicked.connect(self.add_new)
        rem.clicked.connect(self.remove)
        b = QHBoxLayout()
        b.addWidget(add)
        b.addWidget(rem)
        b.addStretch(1)
        note = ("Physical value = DAQ volts × scale + offset. Raw DAQ volts are always saved."
                if direction == "input" else
                "Limits and safe value are in physical units. Output is blocked outside the limits.")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.addWidget(self.table)
        lay.addLayout(b)
        lay.addWidget(label(note, "faint", wrap=True))

    def physical_options(self):
        dev = self.dialog.device_info()
        if self.direction == "input":
            return dev.ai_channels if dev and dev.ai_channels else [f"ai{i}" for i in range(16)]
        return dev.ao_channels if dev and dev.ao_channels else ["ao0", "ao1"]

    def load(self, channels):
        self.table.setRowCount(0)
        self.rows = []
        for c in channels:
            if c.direction == self.direction:
                self._add_row(c)

    def add_new(self):
        used = {r["phys"].currentText() for r in self.rows}
        phys = next((p for p in self.physical_options() if p not in used), self.physical_options()[0])
        n = len(self.rows)
        if self.direction == "input":
            c = ChannelConfig(id=new_id("ai"), name=f"Input {n + 1}", direction="input", physical=phys,
                              color=TRACE_COLORS[(n + 2) % len(TRACE_COLORS)], plot=n)
        else:
            c = ChannelConfig(id=new_id("ao"), name=f"Output {n + 1}", direction="output", physical=phys,
                              role="Custom", color="#8A94A0", out_min=-10, out_max=10, display=False)
        self._add_row(c)

    def remove(self):
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)
            del self.rows[r]
            self.dialog._refresh_confirmation()

    def _add_row(self, c: ChannelConfig):
        r = self.table.rowCount()
        self.table.insertRow(r)
        w = {"id": c.id, "enabled": c.enabled}
        w["name"] = QLineEdit(c.name)
        w["phys"] = _combo(self.physical_options(), c.physical, editable=True)
        w["role"] = _combo(ROLES, c.role)
        w["unit"] = QLineEdit(c.unit)
        w["unit"].setMaximumWidth(60)
        w["scale"] = spin(c.scale, -1e9, 1e9, 6)
        w["offset"] = spin(c.offset, -1e9, 1e9, 4)
        w["plot"] = ispin(c.plot + 1, 1, 16)
        w["plot"].setToolTip("Plot row. Channels with the same number share one plot.")
        w["color"] = ColorButton(c.color)
        w["display"] = _check(c.display)
        if self.direction == "input":
            w["range"] = _combo(AI_RANGES, float(c.hw_range))
            w["term"] = _combo(TERMINALS, c.terminal)
            w["record"] = _check(c.record)
            order = ["name", "phys", "role", "unit", "range", "term", "scale", "offset", "plot", "color",
                     "display", "record"]
        else:
            w["hw_range"] = c.hw_range
            w["min"] = spin(c.out_min, -1e9, 1e9, 4)
            w["max"] = spin(c.out_max, -1e9, 1e9, 4)
            w["safe"] = spin(c.safe_value, -1e9, 1e9, 4)
            order = ["name", "phys", "role", "unit", "scale", "offset", "min", "max", "safe", "plot", "color",
                     "display"]
        for col, key in enumerate(order):
            self.table.setCellWidget(r, col, w[key])
        self.rows.append(w)
        for key in ("phys", "role", "range", "term"):
            if key in w:
                w[key].currentTextChanged.connect(self.dialog._refresh_confirmation)
        self.dialog._refresh_confirmation()

    def channels(self) -> list[ChannelConfig]:
        out = []
        for w in self.rows:
            common = dict(id=w["id"], name=w["name"].text().strip(), direction=self.direction,
                          physical=w["phys"].currentText().strip(), role=w["role"].currentText(),
                          unit=w["unit"].text().strip(), scale=w["scale"].value(), offset=w["offset"].value(),
                          plot=w["plot"].value() - 1, color=w["color"].color, display=w["display"].cb.isChecked(),
                          enabled=w["enabled"])
            if self.direction == "input":
                out.append(ChannelConfig(hw_range=float(w["range"].currentData()), terminal=w["term"].currentText(),
                                         record=w["record"].cb.isChecked(), **common))
            else:
                out.append(ChannelConfig(hw_range=w["hw_range"], out_min=w["min"].value(), out_max=w["max"].value(),
                                         safe_value=w["safe"].value(), record=True, **common))
        return out


class HardwareDialog(QDialog):
    def __init__(self, ws, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Hardware configuration")
        self.resize(1060, 620)
        self.ws = ws
        self.profile = ws.manual_profile.copy()
        self._devices = []

        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        tabs.addTab(self._device_tab(), "Device")
        self.inputs = ChannelTable("input", self)
        self.outputs = ChannelTable("output", self)
        tabs.addTab(self.inputs, "Inputs")
        tabs.addTab(self.outputs, "Outputs")
        tabs.addTab(self._amp_tab(), "Amplifier")

        self.errors = label("", "errorText", wrap=True)
        bb = QDialogButtonBox()
        load = bb.addButton("Load profile…", QDialogButtonBox.ResetRole)
        save = bb.addButton("Save profile as…", QDialogButtonBox.ResetRole)
        check = bb.addButton("Check", QDialogButtonBox.ActionRole)
        bb.addButton(QDialogButtonBox.Cancel)
        ok = bb.addButton("Apply", QDialogButtonBox.AcceptRole)
        ok.setObjectName("primary")
        load.clicked.connect(self._load_file)
        save.clicked.connect(self._save_file)
        check.clicked.connect(lambda: self._validate(show_ok=True))
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self._accept)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs, 1)
        lay.addWidget(self.errors)
        lay.addWidget(bb)
        for combo in (self.cur_ch, self.vm_ch, self.cmd_ch, self.device):
            combo.currentTextChanged.connect(self._refresh_confirmation)
        self.rate.valueChanged.connect(self._refresh_confirmation)
        self._load_profile(self.profile)
        if ws.monitoring:
            self.errors.setText("Monitoring is running. Stop it before applying changes.")
            ok.setEnabled(False)

    # ---- tabs --------------------------------------------------------------
    def _device_tab(self):
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(4, 12, 4, 4)
        f.setVerticalSpacing(9)
        self.backend = QComboBox()
        for k, v in BACKEND_LABELS.items():
            self.backend.addItem(v, k)
        self.backend.currentIndexChanged.connect(self._refresh_devices)
        self.device = QComboBox()
        self.device.setEditable(True)
        self.device.currentIndexChanged.connect(self._device_selected)
        refresh = QPushButton("Scan")
        refresh.clicked.connect(self._refresh_devices)
        dr = QHBoxLayout()
        dr.addWidget(self.device, 1)
        dr.addWidget(refresh)
        self.dev_info = label("", "muted", wrap=True)
        self.name = QLineEdit()
        self.rate = spin(50000, 1, 10_000_000, 0, "S/s per channel", 1000)
        self.lead = spin(250, 10, 5000, 0, "ms", 10)
        self.lead.setToolTip("How far ahead the output stream is written. Manual changes and Stop take effect\n"
                             "within this time. Shorter = more responsive, longer = more robust.")
        self.ring = spin(30, 2, 600, 0, "s", 5)
        self.ring.setToolTip("History kept in memory for display, cursors and pre-record")
        self.calib = QCheckBox("Also store scaled (physical) channels in recordings")
        self.sync = QCheckBox("AI/AO synchronization verified with the loopback test")
        self.sync.setToolTip("Only tick after docs/HARDWARE_VALIDATION.md test 3 has passed on this setup.\n"
                             "Recordings carry this status.")
        f.addRow("Profile name", self.name)
        f.addRow("Backend", self.backend)
        f.addRow("Device", dr)
        f.addRow("", self.dev_info)
        f.addRow("Sampling rate", self.rate)
        f.addRow("Output lead time", self.lead)
        f.addRow("Display history", self.ring)
        f.addRow("", self.calib)
        f.addRow("", self.sync)
        self.lines = {}
        for key in ("gain", "frequency"):
            switch = QCheckBox(key.title() + " telegraph")
            mapping = QWidget()
            row = QHBoxLayout(mapping)
            row.setContentsMargins(0, 0, 0, 0)
            ai = QLineEdit()
            ai.setPlaceholderText("Required AI (e.g. ai2)")
            terminal = _combo(TERMINALS, "Differential")
            row.addWidget(ai)
            row.addWidget(terminal)
            row.addWidget(QLabel("±10 V"))
            f.addRow(switch, mapping)
            self.lines[key] = switch, ai, terminal
            ai.textChanged.connect(self._refresh_confirmation)
            terminal.currentTextChanged.connect(self._refresh_confirmation)
            switch.toggled.connect(mapping.setVisible)
            switch.toggled.connect(self._show_settings)
            mapping.hide()
        self.tg_note = label("Display only. Confirm V-CLAMP, SCALED OUTPUT and input limits. "
                             "Gain requires derived scaling. Conversion and saved values remain manual.",
                             "muted", wrap=True)
        f.addRow("", self.tg_note)
        self.confirm = QCheckBox("Expanded loopback confirmed on last monitored wiring (rechecked at start)")
        self.confirm.clicked.connect(self._confirm_loopback)
        f.addRow("", self.confirm)
        return w

    def _refresh_confirmation(self):
        if not self._loading and self._verified and not self.confirm.isHidden():
            p = self._collect()
            self.confirm.setChecked(bool(p.telegraph and p.telegraph.verified))

    def _show_settings(self):
        shown = any(s.isChecked() for s, _, _ in self.lines.values())
        self.tg_note.setVisible(shown)
        active = self.lines["frequency"][0].isChecked() or (
            self.lines["gain"][0].isChecked() and self.auto.isChecked())
        self.confirm.setVisible(active and self.backend.currentData() != "simulated")
        self.sync.setEnabled(not active)
        self._refresh_confirmation()

    def _confirm_loopback(self, checked):
        p = self._collect()
        candidate = self.ws.loopback_candidate
        if checked and not (p.setting_inputs() and candidate and candidate["request"] == p.wiring()):
            self.errors.setObjectName("errorText")
            self.errors.setText("Unverified. Run and stop monitoring with this wiring before confirming loopback.")
            self._repolish()
            self.confirm.setChecked(False)
            return
        self._verified = candidate if checked else None
        self.errors.clear()

    def _amp_tab(self):
        w = QWidget()
        f = QFormLayout(w)
        f.setContentsMargins(4, 12, 4, 4)
        f.setVerticalSpacing(9)
        self.model = _combo(["Axopatch 200B", "Generic"], "Generic")
        self.alpha = _combo([float(a) for a in AXOPATCH_ALPHAS], 1.0)
        self.beta = _combo([float(b) for b in AXOPATCH_BETAS], 1.0)
        self.filt = _combo([float(x) for x in AXOPATCH_FILTERS_KHZ], 5.0)
        self.cmd_scale = spin(100, -1e6, 1e6, 3, "mV per DAQ V")
        self.vmon_gain = spin(10, 0.001, 1e6, 3, "× Vm")
        self.polarity = QComboBox()
        self.polarity.addItem("Normal", 1)
        self.polarity.addItem("Inverted", -1)
        self.cur_ch, self.vm_ch, self.cmd_ch = QComboBox(), QComboBox(), QComboBox()
        self.auto = QCheckBox("Derive linked channel scales from these settings")
        self.auto.toggled.connect(self._show_settings)
        apply = QPushButton("Apply scaling to channels now")
        apply.clicked.connect(self._apply_amp)
        f.addRow("Model", self.model)
        f.addRow("Gain α", self.alpha)
        f.addRow("β", self.beta)
        f.addRow("Filter (kHz)", self.filt)
        ports = QHBoxLayout()
        ports.addWidget(self.cmd_scale)
        for factor in (100, 20):
            preset = QPushButton(f"{factor} mV/V")
            preset.clicked.connect(lambda checked=False, v=factor: self.cmd_scale.setValue(v))
            ports.addWidget(preset)
        f.addRow("External command input", ports)
        f.addRow("Voltage monitor output", self.vmon_gain)
        f.addRow("Current polarity", self.polarity)
        f.addRow("Current output → input", self.cur_ch)
        f.addRow("Voltage monitor → input", self.vm_ch)
        f.addRow("Command ← output", self.cmd_ch)
        f.addRow("", self.auto)
        f.addRow("", apply)
        f.addRow("", label("Current: I [pA] = V × 1000 / (α·β).  Voltage monitor: Vm [mV] = V × 1000 / gain.  "
                           "Command voltage [mV] = DAQ output [V] × external command input factor (at zero offset). "
                           "Confirm every factor against your amplifier and wiring before use.",
                           "faint", wrap=True))
        return w

    # ---- load / store ----------------------------------------------------------
    def _load_profile(self, p: HardwareProfile):
        self._loading = True
        self.profile = p
        self.name.setText(p.name)
        self.backend.blockSignals(True)
        self.backend.setCurrentIndex(max(0, self.backend.findData(p.backend)))
        self.backend.blockSignals(False)
        self._refresh_devices(select=p.device)
        self.rate.setValue(p.sample_rate)
        self.lead.setValue(p.ao_lead_ms)
        self.ring.setValue(p.ring_seconds)
        self.calib.setChecked(p.store_calibrated)
        self.sync.setChecked(p.sync_verified)
        tg = p.telegraph or TelegraphConfig()
        self._verified = tg.verified
        for key, (switch, ai, terminal) in self.lines.items():
            line = getattr(tg, key)
            switch.setChecked(line.enabled)
            ai.setText(line.physical)
            terminal.setCurrentText(line.terminal)
        self.confirm.setChecked(False)
        self.inputs.load(p.channels)
        self.outputs.load(p.channels)
        a = p.amplifier
        for combo, val in ((self.model, a.model), (self.alpha, float(a.alpha)), (self.beta, float(a.beta)),
                           (self.filt, float(a.filter_khz))):
            i = combo.findData(val)
            if i < 0:
                combo.addItem(str(val), val)
                i = combo.count() - 1
            combo.setCurrentIndex(i)
        self.cmd_scale.setValue(a.command_mv_per_v)
        self.vmon_gain.setValue(a.vmon_gain)
        self.polarity.setCurrentIndex(0 if a.polarity >= 0 else 1)
        self.auto.setChecked(a.auto_scale)
        self._fill_links(p.channels, a)
        self._loading = False
        self._show_settings()

    def _fill_links(self, channels, a):
        for combo, direction, cur in ((self.cur_ch, "input", a.current_channel), (self.vm_ch, "input", a.vmon_channel),
                                      (self.cmd_ch, "output", a.command_channel)):
            combo.clear()
            combo.addItem("Not connected", "")
            for c in channels:
                if c.direction == direction:
                    combo.addItem(f"{c.name} ({c.physical})", c.id)
            combo.setCurrentIndex(max(0, combo.findData(cur)))

    def device_info(self):
        name = self.device.currentText()
        return next((d for d in self._devices if d.name == name), None)

    def _refresh_devices(self, *_, select=None):
        backend = self.backend.currentData()
        self._devices = discover(backend)
        cur = select or self.device.currentText()
        self.device.blockSignals(True)
        self.device.clear()
        for d in self._devices:
            self.device.addItem(d.name)
        if cur and self.device.findText(cur) < 0:
            self.device.addItem(cur)
        self.device.setCurrentText(cur if cur else (self._devices[0].name if self._devices else ""))
        self.device.blockSignals(False)
        self.sync.setVisible(backend != "simulated")
        self._show_settings()
        self._device_selected()

    def _device_selected(self, *_):
        d = self.device_info()
        backend = self.backend.currentData()
        if d:
            text = d.summary()
            if d.notes:
                text += f". {d.notes}"
        elif backend == "nidaqmx":
            text = f"No NI device named '{self.device.currentText()}' was found. {driver_status()}"
        else:
            text = ""
        self.dev_info.setText(text)

    def _collect(self, apply_scaling=True) -> HardwareProfile:
        p = HardwareProfile(name=self.name.text().strip() or "Unnamed", backend=self.backend.currentData(),
                            device=self.device.currentText().strip(), sample_rate=self.rate.value(),
                            ao_lead_ms=self.lead.value(), ring_seconds=self.ring.value(),
                            store_calibrated=self.calib.isChecked(),
                            sync_verified=self.sync.isChecked() and self.backend.currentData() != "simulated")
        p.channels = self.inputs.channels() + self.outputs.channels()
        a = p.amplifier
        a.model = self.model.currentData()
        a.alpha, a.beta, a.filter_khz = self.alpha.currentData(), self.beta.currentData(), self.filt.currentData()
        a.command_mv_per_v, a.vmon_gain = self.cmd_scale.value(), self.vmon_gain.value()
        a.polarity = self.polarity.currentData()
        a.current_channel, a.vmon_channel = self.cur_ch.currentData() or "", self.vm_ch.currentData() or ""
        a.command_channel = self.cmd_ch.currentData() or ""
        a.auto_scale = self.auto.isChecked()
        tg = TelegraphConfig(verified=self._verified)
        for key, (switch, ai, terminal) in self.lines.items():
            setattr(tg, key, TelegraphLine(switch.isChecked(), ai.text().strip(), terminal.currentText()))
        if tg != TelegraphConfig():
            p.telegraph = tg
            if p.setting_inputs():
                p.sync_verified = self.profile.sync_verified
                candidate = self.ws.loopback_candidate
                if tg.verified and (tg.verified.get("request") != p.wiring() or
                                    (candidate and candidate["request"] == p.wiring() and candidate != tg.verified)):
                    tg.verified = None
        if apply_scaling:
            a.apply_to(p.channels)
        return p

    def _apply_amp(self):
        p = self._collect(apply_scaling=False)
        changed = p.amplifier.apply_to(p.channels)
        self._load_profile(p)
        self.errors.setObjectName("muted")
        self.errors.setText(f"Updated scaling: {', '.join(changed)}." if changed else "No linked channels.")
        self._repolish()

    def _repolish(self):
        self.errors.style().unpolish(self.errors)
        self.errors.style().polish(self.errors)

    def _validate(self, show_ok=False) -> bool:
        p = self._collect()
        errs = p.validate(self.device_info())
        if p.setting_inputs() and not p.simulated:
            self.confirm.setChecked(bool(p.telegraph.verified))
            if not p.telegraph.verified and not errs:
                self.errors.setObjectName("muted")
                self.errors.setText("Expanded sync unverified. Confirm loopback after monitoring this configuration.")
                self._repolish()
                return True
        self.errors.setObjectName("errorText" if errs else "muted")
        self.errors.setText("\n".join(errs) if errs else ("Configuration is valid." if show_ok else ""))
        self._repolish()
        return not errs

    def _accept(self):
        if self.ws.monitoring:
            return
        if not self._validate():
            return
        self.result_profile = self._collect()
        self.accept()

    def _load_file(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Load hardware profile", str(paths.hardware_dir()), "JSON (*.json)")
        if fn:
            try:
                self._load_profile(HardwareProfile.load(Path(fn)))
            except Exception as exc:
                self.errors.setText(f"Could not load profile: {exc}")

    def _save_file(self):
        p = self._collect()
        fn, _ = QFileDialog.getSaveFileName(self, "Save hardware profile",
                                            str(paths.hardware_dir() / f"{p.name}.json"), "JSON (*.json)")
        if fn:
            p.save(Path(fn))
