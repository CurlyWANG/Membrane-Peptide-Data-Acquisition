"""Compare completed noise checks for the same stage, channel and voltage."""
import json
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QTableWidget, QTableWidgetItem)


from ..widgets.common import ComboBox
from ..widgets.psd_plot import PsdPlot


class NoiseHistoryDialog(QDialog):
    def __init__(self, root, initial, settings, parent):
        super().__init__(parent)
        self.setWindowTitle("Compare PSD noise checks")
        self.resize(800, 520)
        self.settings = settings
        self.checks = []
        for path in root.rglob("groups.json"):
            if path.parent.parent.name != "PSD":
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if data["groups"] and all(k in data for k in ("channel", "unit", "stage", "simulated")):
                    self.checks.append((path, data))
            except (OSError, ValueError, KeyError):
                continue
        self.checks.sort(key=lambda item: item[1].get("time", ""), reverse=True)
        layout = QVBoxLayout(self)
        self.check = ComboBox()
        for path, data in self.checks:
            self.check.addItem(str(path.parent.relative_to(root)), path)
        layout.addWidget(self.check)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.group = ComboBox()
        row.addWidget(self.group)
        pin = QPushButton("Use selected group as baseline", clicked=self.pin)
        row.addWidget(pin)
        self.plot = PsdPlot()
        self.plot.addLegend()
        self.plot.setLogMode(x=True, y=True)
        self.plot.setLabel("bottom", "Frequency (Hz)")
        layout.addWidget(self.plot)
        self.bands = QTableWidget()
        self.bands.setMaximumHeight(155)
        self.bands.setEditTriggers(QTableWidget.NoEditTriggers)
        layout.addWidget(self.bands)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.check.currentIndexChanged.connect(self.select)
        self.group.currentIndexChanged.connect(self.draw)
        if self.checks:
            ix = self.check.findData(initial)
            self.check.setCurrentIndex(max(0, ix))
            self.select()
        else:
            pin.setEnabled(False)
            self.status.setText("No saved PSD checks in this data root.")

    def select(self):
        _, data = self.checks[self.check.currentIndex()]
        self.group.blockSignals(True)
        self.group.clear()
        for i, g in enumerate(data["groups"], 1):
            self.group.addItem(f"Group {i} · {g['voltage_mV']:+g} mV · {g['duration_s']:g} s")
        self.group.blockSignals(False)
        self.draw()

    def pin(self):
        self.settings.setValue(self.key, str(self.selected))
        self.draw()

    def draw(self):
        ix = self.check.currentIndex()
        path, data = self.checks[ix]
        group = data["groups"][self.group.currentIndex()]
        self.selected = path.parent / group["file"]
        fields = ("channel", "unit", "stage", "simulated", "filter_khz")
        self.key = "psd/reference/" + "/".join(str(data.get(k)) for k in fields) + f"/{group['voltage_mV']:g}"
        series = [("Selected", self.selected, "#329beb")]
        previous = None
        for other, meta in self.checks[ix + 1:]:
            same_experiment = (meta.get("experiment") == data["experiment"] if data.get("experiment")
                               else other.parent.parent == path.parent.parent)
            if same_experiment or any(meta.get(k) != data.get(k) for k in fields):
                continue
            prev = next((g for g in reversed(meta["groups"]) if g["voltage_mV"] == group["voltage_mV"]), None)
            if prev:
                previous = other.parent / prev["file"]
                series.append(("Previous", previous, "#9b9b9b"))
                break
        baseline = self.settings.value(self.key, "")
        if baseline:
            series.append(("Baseline", Path(baseline), "#ed913d"))
        self.plot.clear()
        self.plot.unit = data["unit"]
        self.plot.setLabel("left", f"PSD ({data['unit']}²/Hz)")
        info = [data["stage"]]
        vm = group.get("monitor_mean_mV")
        if vm is not None:
            info.append(f"Measured mean {vm:+.2f} mV")
        if not previous:
            info.append("No matching previous experiment")
        spectra = []
        for label, source, color in series:
            try:
                freq, power = np.loadtxt(source, delimiter=",", skiprows=1, unpack=True)
                ok = (freq > 0) & (power > 0)
                self.plot.plot(freq[ok], power[ok], pen=pg.mkPen(color, width=1.5), name=label)
                spectra.append((label, freq, power))
                info.append(f"{label}: {source.parent.name}/{source.name}")
            except (OSError, ValueError) as exc:
                info.append(str(exc))
        self.plot.refresh_cursor()
        bands = [(10, 100), (100, 1000), (1000, 5000), (10, 5000)]
        self.bands.setRowCount(len(bands))
        self.bands.setColumnCount(1 + len(spectra))
        self.bands.setHorizontalHeaderLabels(["Band (Hz)"] + [f"{s[0]} ({data['unit']} RMS)" for s in spectra])
        for row, (lo, hi) in enumerate(bands):
            self.bands.setItem(row, 0, QTableWidgetItem(f"{lo}–{hi}"))
            supported = all(f[1] <= lo and f[-1] >= hi for _, f, _ in spectra)
            for col, (_, f, power) in enumerate(spectra, 1):
                value = "—"
                if supported:
                    value = f"{np.sqrt(power[(f >= lo) & (f < hi)].sum() * f[1]):.4g}"
                self.bands.setItem(row, col, QTableWidgetItem(value))
        self.bands.resizeColumnsToContents()
        self.status.setText(" · ".join(info))
