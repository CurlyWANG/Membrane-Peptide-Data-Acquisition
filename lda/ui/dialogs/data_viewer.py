"""Data Viewer: open a TDMS file, browse channels with on-demand reading, export a range."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                               QSplitter, QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from ...storage.tdms_reader import RecordingFile
from ..widgets.plot_area import release_plot_menus
from ..widgets.common import file_label, fmt_duration, label, pill, set_state


class DataViewer(QWidget):
    def __init__(self, theme, parent=None, embedded=False):
        super().__init__(parent, Qt.Widget if embedded else Qt.Window)
        self.setWindowTitle("Data viewer")
        self.resize(1200, 760)
        self.theme = theme
        self.file: RecordingFile | None = None
        self.plots = []
        self.region = None
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="TDMS-view")
        self.future = None
        self.request = None
        self.pending = None
        self.generation = 0
        self.poll = QTimer(self, interval=40, timeout=self._finish_read)
        self.overview_key = None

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
        open_b.setVisible(not embedded)       # the Data page has its own "Open other…" next to the file list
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
        charts = QWidget()
        column = QVBoxLayout(charts)
        column.setContentsMargins(0, 0, 0, 0)
        self.overview = pg.PlotWidget(background=theme["surface_alt"])
        self.overview.setFixedHeight(76)
        self.overview.hideAxis("left")
        self.overview.setMouseEnabled(False, False)
        self.overview.hideButtons()
        self.overview_curve = self.overview.plot(pen=theme["trace_i"])
        self.visible_range = pg.LinearRegionItem((0, 1))
        self.overview.addItem(self.visible_range, ignoreBounds=True)
        self.visible_range.sigRegionChangeFinished.connect(self._zoom_overview)
        column.addWidget(label("Whole file · drag the range to zoom", "muted"))
        column.addWidget(self.overview)
        column.addWidget(self.gw, 1)
        from PySide6.QtWidgets import QLabel, QStackedWidget
        self.empty = QLabel("Select a recording on the left to view it.\n"
                            "Open other… browses files outside this experiment.")
        self.empty.setObjectName("emptyState")
        self.empty.setAlignment(Qt.AlignCenter)
        self.chart_stack = QStackedWidget()
        self.chart_stack.addWidget(self.empty)
        self.chart_stack.addWidget(charts)
        split.addWidget(self.chart_stack)
        split.addWidget(side)
        split.setStretchFactor(0, 1)
        split.setSizes([900, 300])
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
        try:
            opened = RecordingFile(path)
        except Exception as exc:
            QMessageBox.warning(self, "Open file", f"Could not open {path.name}: {exc}")
            return
        if self.file:
            self.file.close()
        self.file = f = opened
        self.chart_stack.setCurrentIndex(1)
        self.overview_key = None
        self.overview_curve.clear()
        self.title.setToolTip(str(path))
        self.info.setToolTip(f"Recorded with {f.props.get('app_version', 'unknown')} · {f.props.get('app_commit', 'unknown')}")
        self.title.setText(file_label(path.name))
        st = f.status
        state = "ok" if st == "completed" else ("sim" if st == "external" else "rec")
        self.status.setText({"external": "External TDMS file"}.get(st, st.replace("_", " ")))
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
            fs = f.marker_row(m)
            t = f"{fs / f.rate:9.4f} s" if fs is not None and f.rate else "      —"
            if fs is None and (m.get("file_sample") is not None or m.get("sample") is not None):
                t = "Unmapped (gap or invalid position)"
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
        self.generation += 1
        self.pending = None
        # Include stage plots, which are not in the sampled-channel list.
        for item in self.gw.ci.items:
            release_plot_menus(item)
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
                fs = self.file.marker_row(m)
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
        (x0, x1), _ = self.plots[0][0].viewRange()
        self.visible_range.blockSignals(True)
        self.visible_range.setRegion((x0, x1))
        self.visible_range.blockSignals(False)
        refs = [r for _, r, _ in self.plots]
        overview = next((r for r in self.file.channels if r.unit == "pA"), refs[0])
        self.pending = (self.generation, self.file.path, refs, x0, x1, max(500, self.gw.width()),
                        overview if self.overview_key != self.file.path else None)
        self._start_read()

    def _zoom_overview(self):
        if self.plots:
            self.plots[0][0].setXRange(*self.visible_range.getRegion(), padding=0)

    @staticmethod
    def _read(path, refs, x0, x1, bins, overview):
        # The worker owns its file handle while the operator browses other files.
        with RecordingFile(path) as file:
            curves = []
            for ref in refs:
                idx, values = file.envelope(ref, max(0, int(x0 * ref.rate)), min(ref.length, int(x1 * ref.rate) + 2), bins)
                curves.append((idx / ref.rate, values))
            full = None
            if overview is not None:
                idx, values = file.envelope(overview, 0, overview.length, bins)
                full = idx / overview.rate, values
            return curves, full

    def _start_read(self):
        if self.future is None and self.pending is not None:
            self.request, self.pending = self.pending, None
            self.future = self.worker.submit(self._read, *self.request[1:])
            self.poll.start()

    def _finish_read(self):
        if self.future is None or not self.future.done():
            return
        future, self.future = self.future, None
        self.poll.stop()
        if self.request[0] == self.generation:
            try:
                curves, full = future.result()
                for (_, _, curve), points in zip(self.plots, curves):
                    curve.setData(*points)
                if full is not None:
                    self.overview_key = self.file.path
                    self.overview_curve.setData(*full)
                    if len(full[0]):
                        self.overview.setXRange(0, max(full[0][-1], 1 / self.plots[0][1].rate), padding=0)
            except (ValueError, OSError, KeyError) as exc:
                self.info.setText(f"Could not read waveform: {exc}")
        self._start_read()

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
        self._timer.stop()
        self.poll.stop()
        self.pending = None
        self.worker.shutdown(wait=False, cancel_futures=True)
        if self.file:
            self.file.close()
            self.file = None
        super().closeEvent(e)
