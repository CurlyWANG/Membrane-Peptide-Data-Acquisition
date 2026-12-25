"""Measured Values and Statistics cards (computed from the ring buffer on the UI thread at 5 Hz)."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QHeaderView, QLabel, QMenu, QSizePolicy,
                               QTabWidget, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from ...analysis.noise import rms_noise
from ...analysis.resistance import apparent_conductance_ns, step_resistance
from ..theme import icon
from ..widgets.common import Card, ReadingLabel, fmt_si, fmt_value

DAQ_ROWS = ("v", "i", "g", "r", "n")     # the stage rows below them come from SICM and stay live
SATURATED_TIP = "Not available while the current input is saturated"
STAT_WINDOWS = [0.1, 0.2, 0.5, 1.0, 2.0, 5.0]


class MeasurementsPanel(QWidget):

    def __init__(self, ws, theme, parent=None):
        super().__init__(parent)
        self.ws = ws
        self.theme = theme
        self.avg_s = 0.2
        self.stat_s = 1.0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.stale = False      # the DAQ rows show the last readings of a stopped acquisition
        self.saturated = False  # the shown current input is at its range limit
        self.row_colors = {}
        self.panel = panel = Card("Measured Values", margins=(4, 3, 4, 3), spacing=2)
        lay.addWidget(panel)
        self.mv = Card("Values", margins=(5, 2, 5, 2), spacing=2)
        self.mv.header.hide()
        self.mv.setObjectName("readingsBody")
        g = QGridLayout()
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(1)
        self.rows = {}
        for r, (key, name, tip) in enumerate((
                ("v", "Voltage", "Mean of the voltage input over the averaging window"),
                ("i", "Current", "Mean of the current input over the averaging window"),
                ("g", "Conductance", "Apparent conductance: mean I / mean V"),
                ("r", "Resistance", "ΔV / ΔI across the most recent command step (transient excluded)"),
                ("n", "RMS Noise (I)", "RMS of the current after removing a linear trend"),
                ("Motor Z", "Motor Z", "XE Motors stage position"),
                ("Piezo Z", "Piezo Z", "XE Z Scanner position"))):
            n = QLabel(name, objectName="valueName")
            n.setToolTip(tip)
            v = ReadingLabel("—", objectName="valueBig")
            v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            v.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            v.setMinimumWidth(90)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            g.addWidget(n, r, 0)
            g.addWidget(v, r, 1)
            self.rows[key] = v
        g.setColumnStretch(1, 1)
        self.mv.body.addLayout(g)
        self.sicm_timing = QLabel(objectName="muted")
        self.sicm_timing.setTextFormat(Qt.PlainText)
        self.sicm_timing.setToolTip("Clock offset = SICM time minus acquisition PC time. "
                                    "A positive offset is subtracted from the capture time.")
        self.mv.body.addWidget(self.sicm_timing)
        self.mv.body.addStretch(1)
        gear = panel.add_tool(icon("gear", theme["muted"]), "Averaging window")
        gear.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(gear)
        for ms in (50, 100, 200, 500, 1000):
            a = m.addAction(f"Average over {ms} ms")
            a.triggered.connect(lambda _=False, x=ms: setattr(self, "avg_s", x / 1000))
        gear.setMenu(m)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.mv, "Values")
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setExpanding(True)
        panel.body.addWidget(self.tabs)

        self.raw_card = Card("DAQ ports · raw volts")
        self.raw_grid = QGridLayout()
        self.raw_card.body.addLayout(self.raw_grid)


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
        self.tabs.addTab(self.st, "Stats")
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
            name = "DAQ command" if ch is self.cmd else ch.name
            port = QLabel(f"{ch.physical.upper()} · {name}")
            value = QLabel("—", alignment=Qt.AlignRight | Qt.AlignVCenter)
            tip = "Latest acquired input sample" if ch.is_input else "Command written to the DAQ at the latest acquired sample"
            if ch is self.cmd or ch is self.vm:
                symbol = "Vcmd" if ch is self.cmd else "Vm"
                tip += f" · {symbol} [{ch.unit}] = raw V × {ch.scale:g} + ({ch.offset:g})"
            port.setToolTip(tip)
            value.setToolTip(tip)
            self.raw_grid.addWidget(port, row, 0)
            self.raw_grid.addWidget(value, row, 1)
            self.raw_values.append(value)
        self.ins = ins
        self.idx = {c.id: i for i, c in enumerate(ins)}
        self.n_in = len(ins)
        self.out_idx = {c.id: i for i, c in enumerate(outs)}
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
        self._set_saturated(False)
        self._mark_rows()

    def last_title(self, live, last):
        """Card title for the current state; the microscope window uses it with its own words."""
        if not self.stale:
            return live
        return f"{last} · DAQ fault" if self.ws.last_error else last

    def _mark_rows(self):
        """Grey the DAQ rows and rename the card while they only hold the last readings."""
        self.stale = not self.ws.monitoring and any(self.rows[key].text() != "—" for key in DAQ_ROWS)
        self.panel.title.setText(self.last_title("Measured Values", "Last values"))
        channels = {"v": self.vm, "i": self.cur}
        for key in DAQ_ROWS:
            channel = channels.get(key)
            if self.stale:
                color = self.theme["muted"]
            elif key == "i" and self.saturated:
                color = self.theme["rec"]
            else:
                color = channel.color if channel else ""
            if self.row_colors.get(key) != color:
                self.row_colors[key] = color
                self.rows[key].setStyleSheet(f"color: {color};" if color else "")

    def _set_saturated(self, saturated):
        if self.saturated != saturated:
            self.saturated = saturated
            for key in ("g", "r", "n"):
                self.rows[key].setToolTip(SATURATED_TIP if saturated else "")

    def _set(self, key, value, unit):
        if value == "-0.00":
            value = "0.00"
        self.rows[key].setText(f"{value} {unit}".strip())

    def update_values(self) -> None:
        ws = self.ws
        ring = ws.acquisition.ring
        if ring is None or ring.end == 0 or not ws.monitoring:
            for value in self.raw_values:
                value.setText("—")
            self._mark_rows()
            return
        rate = ws.profile.sample_rate
        start, d = ring.last(max(10, int(self.avg_s * rate)))
        for row, value in enumerate(self.raw_values):
            value.setText(f"{d[row, -1]:.4f} V")
        self.rows["r"].setText("—")
        self.rows["g"].setText("—")
        vm_mean = cur_mean = None
        if self.vm is not None and self.vm.id in self.idx:
            vm_mean = float(np.mean(ws.to_physical(self.vm, d[self.idx[self.vm.id]], start)))
            self._set("v", f"{vm_mean:.2f}", self.vm.unit)
        has_current = self.cur is not None and self.cur.id in self.idx
        self._set_saturated(has_current and self.cur.name in ws.acquisition.stats.get("saturated", set()))
        if self.saturated:
            self.rows["i"].setText("Saturated")
            self.rows["n"].setText("—")
        elif has_current:
            x = ws.to_physical(self.cur, d[self.idx[self.cur.id]], start)
            cur_mean = float(np.mean(x))
            self._set("i", f"{cur_mean:.2f}", self.cur.unit)
            self._set("n", f"{rms_noise(x):.2f}", self.cur.unit)
            if self.cmd is not None and self.cmd.id in self.out_idx:
                step_start, dd = ring.last(int(1.5 * rate))
                res = step_resistance(
                    ws.to_physical(self.cmd, dd[self.n_in + self.out_idx[self.cmd.id]], step_start),
                    ws.to_physical(self.cur, dd[self.idx[self.cur.id]], step_start), rate, 0.005, self.avg_s / 2)
                if res.valid and self.cmd.unit == "mV" and self.cur.unit == "pA":
                    self._set("r", *fmt_si(res.resistance_gohm * 1e9, "Ω"))
                    self.rows["r"].setToolTip(f"ΔV {res.delta_v:.4g} mV, ΔI {res.delta_i:.4g} pA")
                elif not res.valid:
                    self.rows["r"].setToolTip(res.reason)
            v_ref = vm_mean if vm_mean is not None else ws.output_value(self.cmd.id) if self.cmd else None
            if v_ref is not None and self.cur.unit == "pA":
                self._set("g", *fmt_si(apparent_conductance_ns(v_ref, cur_mean) * 1e-9, "S"))
        stat_start, ds = ring.last(max(10, int(self.stat_s * rate)))
        for r, c in enumerate(self.ins):
            x = ws.to_physical(c, ds[r], stat_start)
            for k, val in ((1, np.mean(x)), (2, np.std(x)), (3, np.ptp(x))):
                self.table.item(r, k).setText(fmt_value(float(val), digits=4))
        self._mark_rows()
