"""Data Viewer: open a TDMS file, browse channels with on-demand reading, export a range."""
from __future__ import annotations

import json
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                               QSplitter, QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from ...storage.tdms_reader import RecordingFile
from ..widgets.common import fmt_duration, label, pill, set_state


class DataViewer(QWidget):
    def __init__(self, theme, parent=None, embedded=False):
        super().__init__(parent, Qt.Widget if embedded else Qt.Window)
        self.setWindowTitle("Data viewer")
        self.resize(1200, 760)
        self.theme = theme
        self.file: RecordingFile | None = None
        self.plots = []
        self.region = None

        open_b = QPushButton("Open file…")
        open_b.setObjectName("primary")
        open_b.clicked.connect(self.open_dialog)
        self.title = label("No file open", "")
        self.title.setStyleSheet("font-weight: 600;")
        self.status = pill("", "idle")
        self.info = label("", "muted")
        self.sel_b = QToolButton(text="Select range", checkable=True)
        self.sel_b.toggled.connect(self._toggle_region)
        self.export_b = QPushButton("Export selection to CSV…")
        self.export_b.clicked.connect(self._export)
        self.export_b.setEnabled(False)
        top = QHBoxLayout()
        top.addWidget(open_b)
        top.addSpacing(10)
        top.addWidget(self.title)
        top.addWidget(self.status)
        top.addWidget(self.info, 1)
        top.addWidget(self.sel_b)
        top.addWidget(self.export_b)

        self.channels = QListWidget()
        self.channels.itemChanged.connect(lambda *_: self._build_plots())
        self.meta = QTreeWidget()
        self.meta.setHeaderLabels(["Property", "Value"])
        self.meta.setColumnWidth(0, 170)
        side = QTabWidget()
        side.setDocumentMode(True)
        side.addTab(self.channels, "Channels")
        side.addTab(self.meta, "Metadata")
        self.markers = QListWidget()
        self.markers.itemDoubleClicked.connect(self._goto_marker)
        side.addTab(self.markers, "Markers")

        self.gw = pg.GraphicsLayoutWidget()
        self.gw.setBackground(theme["plot_bg"])
        split = QSplitter()
        split.addWidget(side)
        split.addWidget(self.gw)
        split.setSizes([300, 900])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        self._timer = QTimer(self, singleShot=True, interval=80, timeout=self._redraw)

    def open_dialog(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Open TDMS file", "", "TDMS files (*.tdms)")
        if fn:
            self.open(Path(fn))

    def open(self, path: Path):
        if self.file:
            self.file.close()
        try:
            self.file = RecordingFile(path)
        except Exception as exc:
            QMessageBox.warning(self, "Open file", f"Could not open {path.name}: {exc}")
            return
        f = self.file
        self.title.setText(path.name)
        st = f.status
        state = "ok" if st == "completed" else ("sim" if st == "external" else "rec")
        self.status.setText({"external": "Not an LDA Studio file"}.get(st, st.replace("_", " ")))
        set_state(self.status, state)
        self.status.setMinimumWidth(self.status.fontMetrics().horizontalAdvance(self.status.text()) + 24)
        n = max((c.length for c in f.channels), default=0)
        sim = "  Simulated data." if f.simulated else ""
        self.info.setText(f"{f.rate:,.0f} S/s   {n:,} samples   {fmt_duration(n / f.rate if f.rate else 0)}{sim}")
        self.channels.blockSignals(True)
        self.channels.clear()
        for c in f.channels:
            it = QListWidgetItem(f"{c.group} / {c.name}  ({c.unit})")
            it.setData(256, c.key)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            on = c.group in ("Raw", "Command") if f.is_lda else len([i for i in range(self.channels.count())]) < 4
            it.setCheckState(Qt.Checked if on else Qt.Unchecked)
            self.channels.addItem(it)
        self.channels.blockSignals(False)
        self.meta.clear()
        for k, v in sorted(f.props.items()):
            item = QTreeWidgetItem([k, ""])
            if isinstance(v, str) and v[:1] in "[{":
                try:
                    obj = json.loads(v)
                    item.setText(1, f"{type(obj).__name__} ({len(obj)})")
                    self._json_children(item, obj)
                except Exception:
                    item.setText(1, v)
            else:
                item.setText(1, str(v))
            self.meta.addTopLevelItem(item)
        self.markers.clear()
        for m in f.markers:
            fs = m.get("file_sample")
            t = f"{fs / f.rate:9.4f} s" if fs is not None and f.rate else "      —"
            it = QListWidgetItem(f"{t}   {m.get('kind', '')}: {m.get('label', '')}")
            it.setData(256, fs)
            self.markers.addItem(it)
        self._build_plots()

    def _json_children(self, parent, obj, depth=0):
        if depth > 4:
            return
        items = obj.items() if isinstance(obj, dict) else enumerate(obj)
        for k, v in items:
            child = QTreeWidgetItem([str(k), "" if isinstance(v, (dict, list)) else str(v)])
            parent.addChild(child)
            if isinstance(v, (dict, list)):
                self._json_children(child, v, depth + 1)

    def _selected_refs(self):
        refs = []
        for i in range(self.channels.count()):
            it = self.channels.item(i)
            if it.checkState() == Qt.Checked:
                refs.append(self.file.channel(it.data(256)))
        return refs

    def _build_plots(self):
        self.gw.clear()
        self.plots, self.region = [], None
        self.sel_b.setChecked(False)
        if not self.file:
            return
        refs = self._selected_refs()
        t = self.theme
        for i, r in enumerate(refs):
            p = self.gw.addPlot(row=i, col=0)
            p.showGrid(x=True, y=True, alpha=t["grid"] / 255)
            p.setLabel("left", f"{r.name} ({r.unit})", color=t["muted"])
            p.getAxis("left").setWidth(70)
            p.hideButtons()
            if i < len(refs) - 1:
                p.getAxis("bottom").setStyle(showValues=False)
            else:
                p.setLabel("bottom", "Time in file", units="s", color=t["muted"])
            if self.plots:
                p.setXLink(self.plots[0][0])
            curve = p.plot([], [], pen=pg.mkPen(self._color(r), width=1))
            for m in self.file.markers:
                fs = m.get("file_sample")
                if fs is not None and m.get("kind", "").startswith("protocol"):
                    p.addItem(pg.InfiniteLine(fs / r.rate, pen=pg.mkPen(t["faint"], style=Qt.DotLine)))
            p.sigXRangeChanged.connect(lambda *_: self._timer.start())
            self.plots.append((p, r, curve))
        stage_anchor = self.plots[0][0] if self.plots else None
        for i, (channel, label) in enumerate((("Z", "Motor Z"), ("Piezo Z", "Piezo Z"))):
            points = self.file.stage_points(channel)
            if points is None:
                continue
            p = self.gw.addPlot(row=len(refs) + i, col=0)
            p.setLabel("left", label, units="µm")
            p.getAxis("left").setWidth(70)
            p.setLabel("bottom", "Time in file", units="s")
            p.plot(*points, pen=None, symbol="o", symbolSize=4, symbolBrush=t["accent"])
            if stage_anchor is not None:
                p.setXLink(stage_anchor)
            else:
                stage_anchor = p
        if self.plots:
            n = max(r.length for _, r, _ in self.plots)
            self.plots[0][0].setXRange(0, n / self.plots[0][1].rate, padding=0.01)
            self._redraw()

    def _color(self, ref):
        try:
            hw = self.file.json_prop("hardware_json", {})
            for c in hw.get("channels", []):
                if c.get("id") == ref.props.get("channel_id"):
                    return c.get("color", self.theme["accent"])
        except Exception:
            pass
        return self.theme["accent"]

    def _redraw(self):
        if not self.plots or self.file is None:
            return
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            (x0, x1), _ = self.plots[0][0].viewRange()
            bins = max(500, self.gw.width())
            for p, r, curve in self.plots:
                s, e = max(0, int(x0 * r.rate)), min(r.length, int(x1 * r.rate) + 2)
                idx, y = self.file.envelope(r, s, e, bins)
                curve.setData(idx / r.rate, y)
        finally:
            QGuiApplication.restoreOverrideCursor()

    def _toggle_region(self, on):
        if not self.plots:
            self.sel_b.setChecked(False)
            return
        p = self.plots[0][0]
        if on:
            (x0, x1), _ = p.viewRange()
            self.region = pg.LinearRegionItem([x0 + (x1 - x0) * 0.4, x0 + (x1 - x0) * 0.6])
            p.addItem(self.region)
        elif self.region is not None:
            p.removeItem(self.region)
            self.region = None
        self.export_b.setEnabled(on)

    def _goto_marker(self, item):
        fs = item.data(256)
        if fs is None or not self.plots:
            return
        rate = self.plots[0][1].rate
        (x0, x1), _ = self.plots[0][0].viewRange()
        half = (x1 - x0) / 2
        self.plots[0][0].setXRange(fs / rate - half, fs / rate + half, padding=0)

    def _export(self):
        if not (self.file and self.region):
            return
        a, b = self.region.getRegion()
        refs = [r for _, r, _ in self.plots]
        rate = refs[0].rate
        s, e = max(0, int(a * rate)), int(b * rate)
        fn, _ = QFileDialog.getSaveFileName(self, "Export CSV", str(self.file.path.with_suffix(".csv")), "CSV (*.csv)")
        if fn:
            n = self.file.export_csv(Path(fn), refs, s, e)
            QMessageBox.information(self, "Export", f"Wrote {n:,} rows to {Path(fn).name}.")

    def closeEvent(self, e):
        if self.file:
            self.file.close()
            self.file = None
        super().closeEvent(e)
