"""Plots of one recording: current, a command strip, optional extra channels and the I–V curve.

Draws only what it is given. The curves always hold all points; the vertical range alone leaves out
the step transients, and a text in the corner says which values lie outside.
"""
from __future__ import annotations

import html

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QEvent, QPointF, Qt, QTimer, Signal
from PySide6.QtWidgets import QSplitter

from .plot_area import release_plot_menus

STRIP_HEIGHT, EXTRA_HEIGHT, AXIS_WIDTH = 92, 110, 62
HOVER_MS = 33
IV_SYMBOL_LIMIT = 100       # more points than this are a ramp and read better as a line


def fmt_signed(value):
    text = f"{value:+,.0f}" if abs(value) >= 100 else f"{value:+.3g}"
    return text.replace("-", "−")


class TracePlots(QSplitter):
    range_changed = Signal()
    hovered = Signal(object)        # seconds, or None when the mouse left the plots
    fit_requested = Signal()

    def __init__(self, theme, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.theme = theme
        self.setChildrenCollapsible(False)
        self.gw = pg.GraphicsLayoutWidget()
        self.gw.setBackground(theme["plot_bg"])
        self.gw.setFocusPolicy(Qt.NoFocus)          # the arrow keys stay with the file list
        self.gw.ci.layout.setVerticalSpacing(2)
        self.gw.ci.layout.setContentsMargins(4, 6, 8, 2)
        self.main = self._plot()
        self.strip = self._plot()
        self.gw.addItem(self.main, row=0, col=0)
        self.strip.setFixedHeight(STRIP_HEIGHT)
        self.strip.setXLink(self.main)
        self.strip.setMouseEnabled(x=True, y=False)
        self.main.sigXRangeChanged.connect(lambda *_: self.range_changed.emit())
        self.main.sigRangeChanged.connect(lambda *_: self._decorate())
        self.main.getViewBox().sigResized.connect(lambda *_: self._decorate())
        self.main_curve = self.main.plot([], [], pen=pg.mkPen(theme["trace_i"], width=1))
        self.measured_curve = self.strip.plot([], [], pen=pg.mkPen(theme["plot_fg"], width=1))
        self.command_curve = self.strip.plot([], [], pen=pg.mkPen(theme["trace_v"], width=1))
        self.off_scale = self._corner_text(self.main, theme["armed"])
        self.notice = self._corner_text(self.main, theme["muted"])
        self.plots = []             # [(plot, channel, curve)] of every drawn sampled channel, main first
        self.extras = []            # plots below the strip
        self.markers, self.events = [], []
        self.overview, self.unit, self.seconds = None, "", 0.0

        self.iv = pg.PlotWidget(background=theme["plot_bg"])
        self.iv.setFocusPolicy(Qt.NoFocus)
        self._style(self.iv.getPlotItem())
        self.iv.setLabel("bottom", "Command (mV)", color=theme["muted"])
        self.iv.setLabel("left", "Current (pA)", color=theme["muted"])
        for angle in (0, 90):
            self.iv.addItem(pg.InfiniteLine(0, angle=angle, pen=pg.mkPen(theme["faint"])), ignoreBounds=True)
        self.iv_curve = self.iv.plot([], [], pen=pg.mkPen(theme["trace_i"], width=1), symbolSize=5,
                                     symbolBrush=theme["trace_i"], symbolPen=None)
        self.addWidget(self.gw)
        self.addWidget(self.iv)
        self.setStretchFactor(0, 7)
        self.setStretchFactor(1, 3)
        self.setSizes([700, 300])
        self.iv.hide()
        self.iv_allowed, self.has_iv = True, False

        self.cursors = []
        self._mouse = None
        self._hover_timer = QTimer(self, singleShot=True, interval=HOVER_MS, timeout=self._hover)
        self.gw.scene().sigMouseMoved.connect(self._mouse_moved)
        self.gw.scene().sigMouseClicked.connect(self._clicked)
        self.iv.scene().sigMouseClicked.connect(self._iv_clicked)
        self.gw.viewport().installEventFilter(self)

    # ---- construction ----------------------------------------------------
    def _style(self, plot):
        t = self.theme
        plot.showGrid(x=True, y=True, alpha=t["grid"] / 255)
        plot.hideButtons()
        for side in ("left", "bottom"):
            plot.getAxis(side).enableAutoSIPrefix(False)
        plot.getAxis("left").setWidth(AXIS_WIDTH)

    def _plot(self):
        plot = pg.PlotItem()
        self._style(plot)
        return plot

    def _corner_text(self, plot, color):
        text = pg.LabelItem("", color=color)
        text.setParentItem(plot.getViewBox())
        text.setZValue(20)
        return text

    def _anchor(self, item, corner, offset):
        item.anchor(itemPos=corner, parentPos=corner, offset=offset)

    # ---- content ---------------------------------------------------------
    def show_view(self, view, colors, measured, extras, stages):
        """Lay out the plots for a recording. colors: channel key -> color. Curves are filled by set_curves."""
        strip = view.command is not None and view.main is view.current
        self.overview, self.unit, self.seconds = view.overview, view.main.unit, view.seconds
        main_color = self.theme["trace_i"] if view.main is view.current else colors[view.main.key]
        self.main_curve.setPen(pg.mkPen(main_color, width=1))
        name = "Current" if view.main is view.current else view.main.name
        self.main.setLabel("left", f"{name} ({view.main.unit})" if view.main.unit else name, color=self.theme["muted"])
        for plot in self.extras:
            release_plot_menus(plot)
            self.gw.removeItem(plot)
        self.extras = []
        shown = self.strip in self.gw.ci.items
        if strip and not shown:
            self.gw.addItem(self.strip, row=1, col=0)
        elif shown and not strip:
            self.gw.removeItem(self.strip)
        self.plots = [(self.main, view.main, self.main_curve)]
        self.command_curve.setData([], [])
        self.measured_curve.setData([], [])
        if strip:
            self.strip.setLabel("left", view.command.unit, color=self.theme["muted"])
            self.plots.append((self.strip, view.command, self.command_curve))
            if measured is not None:
                self.plots.append((self.strip, measured, self.measured_curve))
        for ref in extras:
            plot = self._extra(f"{ref.name} ({ref.unit})" if ref.unit else ref.name)
            self.plots.append((plot, ref, plot.plot([], [], pen=pg.mkPen(colors[ref.key], width=1))))
        for name in stages:
            plot = self._extra(f"{name} (µm)")
            plot.plot(*view.stages[name], pen=None, symbol="o", symbolSize=4, symbolBrush=self.theme["accent"])
        rows = [self.main, *([self.strip] if strip else []), *self.extras]
        for plot in rows:
            plot.setLabel("bottom", "Time in file (s)" if plot is rows[-1] else "", color=self.theme["muted"])
            plot.getAxis("bottom").showLabel(plot is rows[-1])
        self._show_markers(view, strip)
        self._show_iv(view)
        self.set_notice("" if view.overview.low is not None else "No finite samples")

    def _extra(self, name):
        plot = self._plot()
        plot.setLabel("left", name, color=self.theme["muted"])
        plot.setFixedHeight(EXTRA_HEIGHT)
        self.gw.addItem(plot, row=2 + len(self.extras), col=0)
        plot.setXLink(self.main)
        self.extras.append(plot)
        return plot

    def _show_markers(self, view, strip):
        for plot, line in self.markers:
            plot.removeItem(line)
        self.markers, self.events = [], []
        t = self.theme
        for marker in view.file.markers:
            row, kind = view.file.marker_row(marker), str(marker.get("kind", ""))
            event = kind == "event"
            if row is None or not (event or kind.startswith("protocol")):
                continue
            seconds = row / view.main.rate
            for plot in (self.main, self.strip) if strip else (self.main,):
                text = {}
                if event and plot is self.main:
                    name = " ".join(filter(None, (str(marker.get(k) or "") for k in ("label", "description"))))
                    text = dict(label=name, labelOpts=dict(position=.95, color=t["trace_v"], anchors=[(0, .5)] * 2))
                line = pg.InfiniteLine(seconds, pen=pg.mkPen(t["plot_fg"] if event else t["faint"], style=(
                    Qt.DashLine if event else Qt.DotLine)), **text)
                plot.addItem(line, ignoreBounds=True)
                self.markers.append((plot, line))
                if text:
                    line.setToolTip(name)
                    self.events.append(line)
        self.events.sort(key=lambda line: line.value())

    def _show_iv(self, view):
        if view.iv is not None:
            few = len(view.iv[0]) <= IV_SYMBOL_LIMIT
            self.iv_curve.setSymbol("o" if few else None)
            self.iv_curve.setData(*view.iv)
            self.iv.enableAutoRange()
        self.has_iv = view.iv is not None
        self.set_iv_allowed(self.iv_allowed)

    def set_iv_allowed(self, allowed):
        """Hide the I–V plot while its space is needed for something else."""
        self.iv_allowed = allowed
        self.iv.setVisible(self.has_iv and allowed)

    def set_curves(self, curves):
        """curves: channel key -> (seconds, values)."""
        for _, ref, curve in self.plots:
            if ref.key in curves:
                curve.setData(*curves[ref.key])

    def drawn(self, key):
        """(x, y) as drawn, or empty arrays."""
        for _, ref, curve in self.plots:
            if ref.key == key and curve.xData is not None:
                return curve.xData, curve.yData
        return np.empty(0), np.empty(0)

    def set_dimmed(self, dimmed):
        for item in (self.main_curve, self.command_curve, self.measured_curve, self.iv_curve,
                     *(line for _, line in self.markers), *(c for p in self.extras for c in p.curves)):
            item.setOpacity(.3 if dimmed else 1)

    def set_notice(self, text):
        if self.notice.text != text:
            self.notice.setText(html.escape(text))
            self._anchor(self.notice, (.5, 0), (0, 6))

    # ---- view range ------------------------------------------------------
    def visible(self):
        return tuple(self.main.viewRange()[0])

    def fit(self):
        """Full length, and the vertical range without step transients."""
        self.main.setXRange(0, self.seconds or 1, padding=.01)
        view = self.overview.view_range() if self.overview else None
        self.main.setYRange(*(view or (-1, 1)), padding=0)
        self.fit_strip()
        for plot in self.extras:
            plot.enableAutoRange(axis="y")
        if self.iv.isVisible():
            self.iv.enableAutoRange()

    def fit_strip(self, keep=False):
        """Fit the vertical range of the command strip to what is drawn. keep: only widen it."""
        values = [curve.yData for plot, _, curve in self.plots if plot is self.strip and curve.yData is not None]
        values = np.concatenate([v[np.isfinite(v)] for v in values]) if values else np.empty(0)
        if len(values):
            low, high = values.min(), values.max()
            margin = max((high - low) * .15, 5.)
            low, high = low - margin, high + margin
            if keep:
                shown = self.strip.viewRange()[1]
                low, high = min(low, shown[0]), max(high, shown[1])
            self.strip.setYRange(low, high, padding=0)

    def center(self, seconds):
        x0, x1 = self.visible()
        half = (x1 - x0) / 2
        self.main.setXRange(seconds - half, seconds + half, padding=0)

    def off_scale_text(self):
        """Step transients outside the current vertical range, with their exact value and time."""
        if self.overview is None or not self.plots:
            return ""
        bottom, top = self.main.viewRange()[1]
        lines = []
        for extreme in self.overview.off_scale():
            if bottom <= extreme.value <= top:
                continue            # zoomed out: it is visible now
            seconds = extreme.row / self.plots[0][1].rate
            lines.append(f"Step transient off scale {'▲' if extreme.value > top else '▼'} "
                         f"{fmt_signed(extreme.value)} {self.unit} at {seconds:.3f} s")
        return "\n".join(lines)

    def _decorate(self):
        text = self.off_scale_text()
        self.off_scale.setText("<br>".join(             # a background keeps it readable on top of a trace
            f'<span style="background-color: {self.theme["plot_bg"]}">&nbsp;{html.escape(line)}&nbsp;</span>'
            for line in text.splitlines()))
        self._anchor(self.off_scale, (1, 1), (-10, -4))
        # Event names: skip those that would cover the previous one; the line itself always stays.
        view = self.main.getViewBox()
        right, end = view.sceneBoundingRect().right(), -np.inf
        x0, x1 = self.visible()
        for line in self.events:
            label = line.label
            x = view.mapViewToScene(QPointF(line.value(), 0)).x()
            width = label.boundingRect().width()
            leftwards = x + width > right
            start = x - width if leftwards else x
            fits = x0 <= line.value() <= x1 and start > end
            label.setVisible(fits)
            if fits:
                anchor = (1, .5) if leftwards else (0, .5)
                if label.anchors[0] != anchor:
                    label.anchors = [anchor] * 2
                    label.updatePosition()
                end = start + width

    # ---- mouse -----------------------------------------------------------
    def _time_plots(self):
        return [plot for plot in self.gw.ci.items if isinstance(plot, pg.PlotItem)]

    def _mouse_moved(self, position):
        self._mouse = position
        if not self._hover_timer.isActive():
            self._hover_timer.start()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Leave:
            self._mouse = None
            self._hover()
        return super().eventFilter(watched, event)

    def _hover(self):
        plot = next((p for p in self._time_plots() if p.getViewBox().sceneBoundingRect().contains(self._mouse)), None) \
            if self._mouse is not None else None
        self.show_cursor(plot.getViewBox().mapSceneToView(self._mouse).x() if plot and self.plots else None)

    def show_cursor(self, seconds):
        if not self.cursors and seconds is not None:
            for plot in (self.main, self.strip):
                line = pg.InfiniteLine(pen=pg.mkPen(self.theme["muted"]))
                plot.addItem(line, ignoreBounds=True)
                self.cursors.append(line)
        for line in self.cursors:
            line.setVisible(seconds is not None)
            if seconds is not None:
                line.setValue(seconds)
        self.hovered.emit(seconds)

    def _clicked(self, event):
        if event.double() and event.button() == Qt.LeftButton and any(
                p.getViewBox().sceneBoundingRect().contains(event.scenePos()) for p in self._time_plots()):
            event.accept()
            self.fit_requested.emit()

    def _iv_clicked(self, event):
        if event.double():
            event.accept()
            self.iv.enableAutoRange()

    def release(self):
        self._hover_timer.stop()
        self.gw.viewport().removeEventFilter(self)
        for plot in (self.main, self.strip, *self.extras, self.iv.getPlotItem()):
            if plot.ctrlMenu is not None:
                release_plot_menus(plot)
