"""PSD plot with a readout of the measured bins under the pointer."""
import math

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel


class PsdPlot(pg.PlotWidget):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.unit = ""
        self._pointer = None
        pen = pg.mkPen("#8293a4", style=Qt.PenStyle.DashLine)
        self.vertical = pg.InfiniteLine(angle=90, pen=pen)
        self.horizontal = pg.InfiniteLine(angle=0, pen=pen)
        # PlotItem.clear() removes the spectra when changing history groups.
        # Keep the cursor in the ViewBox so it survives those redraws.
        for line in (self.vertical, self.horizontal):
            line.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self.getViewBox().addItem(line, ignoreBounds=True)
            line.setZValue(10)
            line.hide()
        self.readout = QLabel(self.viewport())
        self.readout.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.readout.setStyleSheet("background: #263443; color: white; padding: 3px 6px;")
        self.readout.hide()
        self.scene().sigMouseMoved.connect(self._move_cursor)
        self.getViewBox().sigRangeChanged.connect(self.refresh_cursor)

    def _move_cursor(self, pos):
        self._pointer = pos
        self.refresh_cursor()

    def leaveEvent(self, event):
        self._pointer = None
        self.refresh_cursor()
        super().leaveEvent(event)

    def refresh_cursor(self, *_):
        vb = self.getViewBox()
        rect = vb.sceneBoundingRect()
        rows = []
        if self._pointer is not None and rect.contains(self._pointer):
            log_x = vb.mapSceneToView(self._pointer).x()
            for curve in self.listDataItems():
                x, y = curve.xData, curve.yData
                if x is None or not len(x) or not curve.isVisible():
                    continue
                if not math.log10(x[0]) <= log_x <= math.log10(x[-1]):
                    continue
                i = min(int(np.searchsorted(x, 10 ** log_x)), len(x) - 1)
                if i and log_x < (math.log10(x[i - 1]) + math.log10(x[i])) / 2:
                    i -= 1
                if not np.isfinite(y[i]) or y[i] <= 0:
                    continue
                if not rows:
                    self.vertical.setPos(math.log10(x[i]))
                    self.horizontal.setPos(math.log10(y[i]))
                name = curve.name()
                label = f"{name}   " if name else ""
                rows.append(f"{label}{x[i]:.5g} Hz   {y[i]:.5g} {self.unit}²/Hz")
        for line in (self.vertical, self.horizontal):
            line.setVisible(bool(rows))
        if rows:
            self.readout.setText("\n".join(rows))
            self.readout.adjustSize()
            corner = self.mapFromScene(rect.topRight())
            self.readout.move(max(0, corner.x() - self.readout.width() - 6), corner.y() + 6)
        self.readout.setVisible(bool(rows))
