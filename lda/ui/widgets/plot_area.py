"""Display Engine: live plots fed from the acquisition ring buffer.

Display only reads copies of the ring buffer; Live/History, zooming or slow drawing never
affect acquisition or recording. Decimation is min/max per pixel column so short events stay
visible; it never touches saved data. Traces use cosmetic 1-px solid pens (wider or dashed
pens measured 5-10x slower to draw on Retina displays).
"""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
import shiboken6
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QHBoxLayout, QLabel, QMenu, QPushButton, QSizePolicy,
                               QSplitter, QToolButton, QVBoxLayout, QWidget)

from ...analysis.decimate import minmax
from ..theme import icon
from .common import ComboBox, fmt_value

ABBR = {"Voltage": "V", "Current": "I", "Command": "Cmd", "Position": "Z"}


def release_plot_menus(root):
    """Retire pyqtgraph 0.14's parentless menus on the GUI thread."""
    if isinstance(root, pg.PlotItem):
        items = (root,)
    else:
        plots = (root,) if isinstance(root, pg.PlotWidget) else root.findChildren(pg.PlotWidget)
        items = (plot.getPlotItem() for plot in plots)
    for item in items:
        if item is None:
            continue
        # Hold both wrappers until the two context menu providers are
        # disabled. setMenuEnabled clears ViewBox.menu but not ctrlMenu.
        menus = item.getViewBox().menu, item.ctrlMenu
        item.setMenuEnabled(False)
        item.ctrlMenu = None
        for menu in menus:
            if menu is not None and shiboken6.isValid(menu):
                shiboken6.delete(menu)


class PlotArea(QWidget):
    def __init__(self, ws, theme, parent=None):
        super().__init__(parent)
        self.ws = ws
        self.theme = theme
        self.window_s = 10.0
        self.frozen = False
        self.cursors_on = False
        self.curves, self.plots, self.cursor_lines, self.markers = [], [], [], []
        self._last_key = None
        self._checks = {}

        bar = QWidget()
        bl = self.toolbar = QHBoxLayout(bar)
        bl.setContentsMargins(8, 6, 8, 4)
        bl.setSpacing(6)
        self.live_b = QPushButton("Live", objectName="seg", checkable=True, checked=True)
        self.hist_b = QPushButton("History", objectName="seg", checkable=True)
        seg = QButtonGroup(self)
        seg.setExclusive(True)
        for b in (self.live_b, self.hist_b):
            seg.addButton(b)
        self.hist_b.toggled.connect(self.set_frozen)
        seg_w = QWidget()
        sl = QHBoxLayout(seg_w)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        sl.addWidget(self.live_b)
        sl.addWidget(self.hist_b)
        bl.addWidget(seg_w)
        bl.addSpacing(6)

        def tool(kind, tip, cb=None, checkable=False):
            b = QToolButton(objectName="tool", checkable=checkable)
            b.setIcon(icon(kind, theme["text"]))
            b.setToolTip(tip)
            if cb:
                (b.toggled if checkable else b.clicked).connect(cb)
            bl.addWidget(b)
            return b

        self.pause_b = tool("pause", "Pause the display (acquisition and recording continue)",
                            lambda: self.hist_b.setChecked(not self.frozen) if not self.frozen else self.live_b.setChecked(True))
        bl.addSpacing(4)
        zoom = QToolButton(text="View", objectName="bar")
        zoom.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(zoom)
        menu.addAction("Zoom in", lambda: self._zoom(0.5))
        menu.addAction("Zoom out", lambda: self._zoom(2.0))
        self.box_b = tool("fit", "Box zoom", self._mouse_mode, checkable=True)
        self.pan_b = tool("pan", "Pan", self._mouse_mode, checkable=True)
        for button in (self.box_b, self.pan_b):
            button.hide()
            action = menu.addAction(button.toolTip(), button.click)
            action.setCheckable(True)
            button.toggled.connect(action.setChecked)
        zoom.setMenu(menu)
        bl.addWidget(zoom)
        self.cursor_b = tool("cursor", "Two measurement cursors", self.set_cursors, checkable=True)
        self.cursor_b.setText("Cursors")
        self.cursor_b.setToolButtonStyle(Qt.ToolButtonTextOnly)
        mg = QButtonGroup(self)
        mg.addButton(self.box_b)
        mg.addButton(self.pan_b)
        self.pan_b.setChecked(True)
        bl.addSpacing(6)
        bl.addWidget(QLabel("Y Scale:"))
        self.yscale = ComboBox()
        self.yscale.addItems(["Auto", "Manual"])
        self.yscale.setFixedWidth(84)
        self.yscale.currentIndexChanged.connect(self._yscale_changed)
        bl.addWidget(self.yscale)
        self.fit_y_b = QPushButton("Fit Y")
        self.fit_y_b.setToolTip("Refresh the visible traces and resume automatic Y scaling")
        self.fit_y_b.clicked.connect(self.auto_scale)
        bl.addWidget(self.fit_y_b)
        self.cursor_label = QLabel("", objectName="muted")
        self.cursor_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bl.addWidget(self.cursor_label, 1)
        self.check_box = QWidget()
        self.check_l = QHBoxLayout(self.check_box)
        self.check_l.setContentsMargins(0, 0, 0, 0)
        self.check_l.setSpacing(12)
        bl.addWidget(self.check_box)

        self.gw = QSplitter(Qt.Vertical)
        self.gw.setChildrenCollapsible(False)
        self.gw.setHandleWidth(7)
        self.empty = QLabel("Start monitoring to see live signals.", self)
        self.empty.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.empty.setObjectName("muted")
        self.empty.setAlignment(Qt.AlignCenter)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(bar)
        lay.addWidget(self.gw, 1)
        self._reload_timer = QTimer(self, singleShot=True, interval=40, timeout=self._reload_frozen)

    # ------------------------------------------------------------------
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.empty.setGeometry(self.gw.rect().translated(self.gw.mapTo(self, QPoint())))

    def apply_theme(self, theme) -> None:
        self.theme = theme
        self.rebuild(self.ws.profile)

    def set_window(self, seconds: float) -> None:
        self.window_s = float(seconds)
        self._last_key = None

    def rebuild(self, profile) -> None:
        t = self.theme
        while self.gw.count():
            widget = self.gw.widget(0)
            release_plot_menus(widget)
            widget.setParent(None)
            widget.deleteLater()
        self.curves, self.plots, self.cursor_lines, self.markers = [], [], [], []
        self._last_key = None
        n_in = len(profile.inputs())
        chans = [(i, c) for i, c in enumerate(profile.inputs()) if c.display]
        chans += [(n_in + j, c) for j, c in enumerate(profile.outputs()) if c.display]
        rows = sorted({c.plot for _, c in chans})
        fg = QColor(t["plot_fg"])
        font = QFont()
        font.setPointSizeF(max(8.0, font.pointSizeF() - 1))
        for r_i, r in enumerate(rows):
            members = [(ri, c) for ri, c in chans if c.plot == r]
            view = pg.PlotWidget(background=t["plot_bg"])
            view.setMinimumHeight(55)
            self.gw.addWidget(view)
            plot = view.getPlotItem()
            plot.showGrid(x=True, y=True, alpha=t["grid"] / 255)
            plot.setMouseEnabled(x=self.frozen, y=True)
            plot.getViewBox().setAutoVisible(y=True)
            plot.hideButtons()
            for ax in ("left", "bottom"):
                a = plot.getAxis(ax)
                a.setPen(pg.mkPen(t["border_strong"]))
                a.setTextPen(pg.mkPen(fg))
                a.setTickFont(font)
                a.setStyle(maxTickLevel=1)
            plot.getAxis("left").setWidth(62)
            plot.getAxis("left").enableAutoSIPrefix(False)
            units = {c.unit for _, c in members}
            sym = "/".join(ABBR.get(c.role, c.name) for _, c in members)
            plot.setLabel("left", f"{sym} ({units.pop()})" if len(units) == 1 else sym, color=t["muted"])
            if r_i < len(rows) - 1:
                plot.getAxis("bottom").setStyle(showValues=False)
            else:
                plot.setLabel("bottom", "Time (s)", color=t["muted"])
            if self.plots:
                plot.setXLink(self.plots[0])
            plot.sigXRangeChanged.connect(self._x_changed)
            for ri, c in members:
                pen = pg.mkPen(c.color, width=1)
                pen.setCosmetic(True)
                curve = plot.plot([], [], pen=pen, name=c.name)
                curve.setClipToView(True)
                self.curves.append((plot, ri, c, curve))
            self.plots.append(plot)
        self.gw.setSizes([1000] * len(rows))
        for index in range(1, self.gw.count()):
            self.gw.handle(index).setToolTip("Drag to resize plots")
        self._build_checks()
        self._mouse_mode()
        self._yscale_changed()
        if self.cursors_on:
            self._make_cursors()
        self.empty.raise_()

    def _build_checks(self):
        while self.check_l.count():
            w = self.check_l.takeAt(0).widget()
            if w:
                w.deleteLater()
        for _p, _ri, c, curve in self.curves:
            caption = f"{ABBR.get(c.role, c.name)} ({c.name})"
            if c.id == self.ws.profile.amplifier.command_channel:
                caption = f"Command voltage ({c.unit})"
            cb = QCheckBox(ABBR.get(c.role, c.name))
            cb.setToolTip(caption)
            cb.setChecked(True)
            cb.toggled.connect(curve.setVisible)
            self.check_l.addWidget(cb)

    # ------------------------------------------------------------------
    def set_frozen(self, on: bool) -> None:
        self.frozen = on
        for p in self.plots:
            p.setMouseEnabled(x=on, y=True)
        self.pause_b.setIcon(icon("play" if on else "pause", self.theme["text"]))
        self.pause_b.setToolTip("Resume the live view" if on else "Pause the display (acquisition continues)")
        if not on:
            self._last_key = None
            self.refresh()

    def _mouse_mode(self, *_):
        mode = pg.ViewBox.RectMode if self.box_b.isChecked() else pg.ViewBox.PanMode
        for p in self.plots:
            p.getViewBox().setMouseMode(mode)

    def _yscale_changed(self, *_):
        auto = self.yscale.currentIndex() == 0
        for p in self.plots:
            if auto:
                p.enableAutoRange(axis="y")
            else:
                p.disableAutoRange(axis="y")

    def auto_scale(self) -> None:
        if self.frozen:
            self._reload_frozen()
        else:
            self.refresh()
        self.yscale.setCurrentIndex(0)
        self._yscale_changed()
        for plot in self.plots:
            plot.getViewBox().updateAutoRange()

    def _zoom(self, factor: float) -> None:
        if not self.plots:
            return
        self.yscale.blockSignals(True)
        self.yscale.setCurrentIndex(1)
        self.yscale.blockSignals(False)
        for p in self.plots:
            (x0, x1), (y0, y1) = p.viewRange()
            yc, yh = (y0 + y1) / 2, (y1 - y0) / 2 * factor
            p.disableAutoRange(axis="y")
            p.setYRange(yc - yh, yc + yh, padding=0)
        if self.frozen:
            (x0, x1), _ = self.plots[0].viewRange()
            xc, xh = (x0 + x1) / 2, (x1 - x0) / 2 * factor
            self.plots[0].setXRange(xc - xh, xc + xh, padding=0)

    def refresh(self) -> None:
        ws = self.ws
        ring = ws.acquisition.ring
        has_data = ring is not None and ring.end > 0
        self.empty.setVisible(not has_data and not self.gw.isHidden())
        if not has_data or self.frozen or not self.curves:
            return
        rate = ws.profile.sample_rate
        n = int(self.window_s * rate)
        end = ring.end
        key = (end, self.window_s, self.gw.width())
        if key == self._last_key:
            return
        self._last_key = key
        start, data = ring.get(end - n, end)
        self._draw(start, data, rate, self.gw.width())
        t1 = max(end / rate, self.window_s)
        self.plots[0].setXRange(t1 - self.window_s, t1, padding=0)

    def _draw(self, start, data, rate, width_px) -> None:
        if data.shape[1] == 0:
            return
        x = (start + np.arange(data.shape[1])) / rate
        max_pts = max(400, int(width_px) * 2)
        for _plot, ri, c, curve in self.curves:
            if ri < data.shape[0] and curve.isVisible():
                xx, yy = minmax(x, self.ws.to_physical(c, data[ri], start), max_pts)
                curve.setData(xx, yy, connect="finite")

    def _x_changed(self, *_):
        if self.frozen and not self._reload_timer.isActive():
            self._reload_timer.start()

    def _reload_frozen(self) -> None:
        ring = self.ws.acquisition.ring
        if ring is None or not self.plots:
            return
        rate = self.ws.profile.sample_rate
        (x0, x1), _ = self.plots[0].viewRange()
        s, data = ring.get(int(x0 * rate), int(x1 * rate) + 1)
        self._draw(s, data, rate, self.gw.width())

    # ---- cursors ----------------------------------------------------------
    def set_cursors(self, on: bool) -> None:
        self.cursors_on = on
        for p, line in self.cursor_lines:
            p.removeItem(line)
        self.cursor_lines = []
        if on:
            self._make_cursors()
        else:
            self.cursor_label.setText("")

    def _make_cursors(self) -> None:
        if not self.plots:
            return
        (x0, x1), _ = self.plots[0].viewRange()
        self._cursor_pos = [x0 + (x1 - x0) / 3, x0 + 2 * (x1 - x0) / 3]
        colors = [self.theme["accent"], self.theme["armed"]]
        for k in range(2):
            for p in self.plots:
                line = pg.InfiniteLine(pos=self._cursor_pos[k], angle=90, movable=True,
                                       pen=pg.mkPen(colors[k], width=1), hoverPen=pg.mkPen(colors[k], width=2))
                line.cursor_index = k
                line.sigPositionChanged.connect(self._cursor_moved)
                p.addItem(line)
                self.cursor_lines.append((p, line))
        self._update_cursor_text()

    def _cursor_moved(self, line) -> None:
        k = line.cursor_index
        self._cursor_pos[k] = line.value()
        for _p, other in self.cursor_lines:
            if other is not line and other.cursor_index == k and other.value() != line.value():
                other.blockSignals(True)
                other.setValue(line.value())
                other.blockSignals(False)
        self._update_cursor_text()

    def _update_cursor_text(self) -> None:
        ring = self.ws.acquisition.ring
        a, b = self._cursor_pos
        parts = [f"Δt {fmt_value((b - a) * 1000, 'ms')}"]
        if ring is not None:
            rate = self.ws.profile.sample_rate
            for _p, ri, c, _cv in self.curves:
                va, vb = self._value_at(ring, ri, c, a, rate), self._value_at(ring, ri, c, b, rate)
                if va is not None and vb is not None:
                    parts.append(f"Δ{ABBR.get(c.role, c.name)} {fmt_value(vb - va, c.unit)}")
        self.cursor_label.setText("   ".join(parts))

    def _value_at(self, ring, row, c, t, rate):
        k = int(round(t * rate))
        start, d = ring.get(k, k + 1)
        if d.shape[1] == 0 or row >= d.shape[0]:
            return None
        return float(self.ws.to_physical(c, d[row], start)[0])

    # ---- event markers ------------------------------------------------------
    def add_marker(self, sample: int, text: str) -> None:
        if sample is None or not self.plots:
            return
        t = sample / self.ws.profile.sample_rate
        lines = []
        for i, p in enumerate(self.plots):
            line = pg.InfiniteLine(pos=t, angle=90, movable=False,
                                   pen=pg.mkPen(self.theme["faint"], width=1, style=Qt.DotLine),
                                   label=text if i == 0 else None,
                                   labelOpts={"position": 0.97 - 0.1 * (len(self.markers) % 4),
                                              "color": self.theme["rec"] if "Recording" in text else self.theme["muted"],
                                              "fill": pg.mkBrush(QColor(self.theme["surface"]).red(),
                                                                 QColor(self.theme["surface"]).green(),
                                                                 QColor(self.theme["surface"]).blue(), 225),
                                              "anchors": [(0, 0), (0, 0)]})
            p.addItem(line)
            lines.append((p, line))
        self.markers.append((sample, lines))
        while len(self.markers) > 40:
            _, old = self.markers.pop(0)
            for p, line in old:
                p.removeItem(line)
