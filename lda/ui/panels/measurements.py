"""Measured Values and Statistics cards (computed from the ring buffer on the UI thread at 5 Hz)."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QMenu, QSizePolicy,
                               QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from ...analysis.noise import rms_noise
from ...analysis.resistance import apparent_conductance_ns, step_resistance
from ...hardware.config import AXOPATCH_ALPHAS, AXOPATCH_BETAS, AXOPATCH_FILTERS_KHZ
from ..theme import icon
from ..widgets.common import Card, fmt_si, fmt_value

STAT_WINDOWS = [0.1, 0.2, 0.5, 1.0, 2.0, 5.0]


class MeasurementsPanel(QWidget):
    amplifier_changed = Signal(dict)

    def __init__(self, ws, theme, parent=None):
        super().__init__(parent)
        self.ws = ws
        self.theme = theme
        self.avg_s = 0.2
        self.stat_s = 1.0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.mv = Card("Measured Values")
        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(9)
        self.rows = {}
        for r, (key, name, tip) in enumerate((
                ("v", "Membrane Voltage (Vm)", "Mean of the voltage input over the averaging window"),
                ("i", "Membrane Current (I)", "Mean of the current input over the averaging window"),
                ("g", "Conductance (G)", "Apparent conductance: mean I / mean V"),
                ("r", "Resistance (R)", "ΔV / ΔI across the most recent command step (transient excluded)"),
                ("n", "RMS Noise (I)", "RMS of the current after removing a linear trend"))):
            n = QLabel(name, objectName="valueName")
            n.setToolTip(tip)
            v = QLabel("—", objectName="valueBig")
            v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            v.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            v.setMinimumWidth(90)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            g.addWidget(n, r, 0)
            g.addWidget(v, r, 1)
            self.rows[key] = v
        g.setColumnStretch(1, 1)
        self.mv.body.addLayout(g)
        gear = self.mv.add_tool(icon("gear", theme["muted"]), "Averaging window")
        gear.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(gear)
        for ms in (50, 100, 200, 500, 1000):
            a = m.addAction(f"Average over {ms} ms")
            a.triggered.connect(lambda _=False, x=ms: setattr(self, "avg_s", x / 1000))
        gear.setMenu(m)

        self.amp_row = QWidget()
        al = QGridLayout(self.amp_row)
        al.setContentsMargins(0, 4, 0, 0)
        al.setHorizontalSpacing(4)
        al.setVerticalSpacing(4)
        self.alpha, self.beta, self.filt = QComboBox(), QComboBox(), QComboBox()
        for combo, vals, fmt in ((self.alpha, AXOPATCH_ALPHAS, "{:g}"), (self.beta, AXOPATCH_BETAS, "{:g}"),
                                 (self.filt, AXOPATCH_FILTERS_KHZ, "{:g} kHz")):
            for v in vals:
                combo.addItem(fmt.format(v), float(v))
            combo.activated.connect(self._amp_edited)
        for i, (lbl, w) in enumerate((("Gain α", self.alpha), ("β", self.beta), ("Filter", self.filt))):
            al.addWidget(QLabel(lbl, objectName="muted"), i // 2, (i % 2) * 2)
            al.addWidget(w, i // 2, (i % 2) * 2 + 1)
        al.setColumnStretch(1, 1)
        al.setColumnStretch(3, 1)
        self.amp_row.setToolTip("Axopatch settings. Must match the amplifier front panel; changes are logged "
                                "with their sample index.")
        self.mv.body.addWidget(self.amp_row)
        lay.addWidget(self.mv)

        self.raw_card = Card("DAQ ports · raw volts")
        self.raw_grid = QGridLayout()
        self.raw_card.body.addLayout(self.raw_grid)
        lay.addWidget(self.raw_card)

        self.st = Card("Statistics (Window: 1.00 s)")
        self.table = QTableWidget(0, 4, objectName="plain")
        self.table.setHorizontalHeaderLabels(["Channel", "Mean", "Std", "Pk-Pk"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.st.body.addWidget(self.table)
        sgear = self.st.add_tool(icon("gear", theme["muted"]), "Statistics window")
        sgear.setPopupMode(QToolButton.InstantPopup)
        sm = QMenu(sgear)
        for s in STAT_WINDOWS:
            a = sm.addAction(f"{s:.2f} s")
            a.triggered.connect(lambda _=False, x=s: self._set_stat(x))
        sgear.setMenu(sm)
        lay.addWidget(self.st)
        lay.addStretch(1)
        self.configure(ws.profile)

    def _set_stat(self, s):
        self.stat_s = s
        self.st.title.setText(f"Statistics (Window: {s:.2f} s)")

    def configure(self, profile):
        amp = profile.amplifier
        ins, outs = profile.inputs(), profile.outputs()

        def pick(chans, cid, role):
            for c in chans:
                if c.id == cid:
                    return c
            return next((c for c in chans if c.role == role), None)

        self.cur = pick(ins, amp.current_channel, "Current")
        self.vm = pick(ins, amp.vmon_channel, "Voltage")
        self.cmd = pick(outs, amp.command_channel, "Command")
        while self.raw_grid.count():
            self.raw_grid.takeAt(0).widget().deleteLater()
        self.raw_values = []
        for row, ch in enumerate(ins + outs):
            name = "V command" if ch is self.cmd else ch.name
            port = QLabel(f"{ch.physical.upper()} · {name}")
            value = QLabel("—", alignment=Qt.AlignRight)
            tip = "Latest acquired input sample" if ch.is_input else "Command written to the DAQ at the latest acquired sample"
            if ch is self.cmd or ch is self.vm:
                tip += f" · Vm [{ch.unit}] = raw V × {ch.scale:g} + ({ch.offset:g})"
            port.setToolTip(tip)
            value.setToolTip(tip)
            self.raw_grid.addWidget(port, row, 0)
            self.raw_grid.addWidget(value, row, 1)
            self.raw_values.append(value)
        self.ins = ins
        self.idx = {c.id: i for i, c in enumerate(ins)}
        self.n_in = len(ins)
        self.out_idx = {c.id: i for i, c in enumerate(outs)}
        for key, ch in (("v", self.vm), ("i", self.cur)):
            if ch is not None:
                self.rows[key].setStyleSheet(f"color: {ch.color};")
        self.amp_row.setVisible(amp.is_axopatch)
        for combo, val in ((self.alpha, amp.alpha), (self.beta, amp.beta), (self.filt, amp.filter_khz)):
            i = combo.findData(float(val))
            if i < 0:
                combo.addItem(f"{val:g}", float(val))
                i = combo.count() - 1
            combo.setCurrentIndex(i)
        self.table.setRowCount(len(ins))
        for r, c in enumerate(ins):
            sym = {"Voltage": "V", "Current": "I"}.get(c.role, c.name)
            self.table.setItem(r, 0, QTableWidgetItem(f"{sym} ({c.unit})"))
            for k in range(1, 4):
                it = QTableWidgetItem("—")
                it.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(r, k, it)
        self.table.setFixedHeight(28 + 26 * max(1, len(ins)))
        for v in self.rows.values():
            v.setText("—")

    def _amp_edited(self, *_):
        self.amplifier_changed.emit({"alpha": self.alpha.currentData(), "beta": self.beta.currentData(),
                                     "filter_khz": self.filt.currentData()})

    def _set(self, key, value, unit):
        self.rows[key].setText(f"{value} {unit}".strip())

    def update_values(self) -> None:
        ws = self.ws
        ring = ws.acquisition.ring
        if ring is None or ring.end == 0 or not ws.monitoring:
            for value in self.raw_values:
                value.setText("—")
            return
        rate = ws.profile.sample_rate
        _, d = ring.last(max(10, int(self.avg_s * rate)))
        for row, value in enumerate(self.raw_values):
            value.setText(fmt_value(float(d[row, -1]), "V", digits=5))
        vm_mean = cur_mean = None
        if self.vm is not None and self.vm.id in self.idx:
            vm_mean = float(np.mean(self.vm.to_physical(d[self.idx[self.vm.id]])))
            self._set("v", fmt_value(vm_mean), self.vm.unit)
        sat = ws.acquisition.stats.get("saturated", set())
        if self.cur is not None and self.cur.id in self.idx:
            x = self.cur.to_physical(d[self.idx[self.cur.id]])
            cur_mean = float(np.mean(x))
            self._set("i", "saturated" if self.cur.name in sat else fmt_value(cur_mean), "" if self.cur.name in sat else self.cur.unit)
            self._set("n", fmt_value(rms_noise(x)), self.cur.unit)
            if self.cmd is not None and self.cmd.id in self.out_idx:
                _, dd = ring.last(int(1.5 * rate))
                res = step_resistance(self.cmd.to_physical(dd[self.n_in + self.out_idx[self.cmd.id]]),
                                      self.cur.to_physical(dd[self.idx[self.cur.id]]), rate, 0.005, self.avg_s / 2,
                                      saturated=self.cur.name in sat)
                if res.valid and self.cmd.unit == "mV" and self.cur.unit == "pA":
                    self._set("r", *fmt_si(res.resistance_gohm * 1e9, "Ω"))
                    self.rows["r"].setToolTip(f"ΔV {res.delta_v:.4g} mV, ΔI {res.delta_i:.4g} pA")
                elif not res.valid:
                    self.rows["r"].setToolTip(res.reason)
            v_ref = vm_mean if vm_mean is not None else ws.output_value(self.cmd.id) if self.cmd else None
            if v_ref is not None and self.cur.unit == "pA":
                self._set("g", *fmt_si(apparent_conductance_ns(v_ref, cur_mean) * 1e-9, "S"))
        _, ds = ring.last(max(10, int(self.stat_s * rate)))
        for r, c in enumerate(self.ins):
            x = c.to_physical(ds[r])
            for k, val in ((1, np.mean(x)), (2, np.std(x)), (3, np.ptp(x))):
                self.table.item(r, k).setText(fmt_value(float(val), digits=4))
