"""Small shared widgets and formatting helpers."""
from __future__ import annotations

import math

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import (QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSpinBox,
                               QWidget)


class StateButton(QPushButton):
    """Reserve all known labels without freezing pixel sizes or changing live text.

    Qt supplies style, icon and DPI sizing; only the text extent is enlarged.
    Recompute on every request so font/style changes remain supported.
    """
    def __init__(self, text, *, labels=(), **kwargs):
        self._labels = (text, *labels)
        super().__init__(text, **kwargs)

    def sizeHint(self):
        size = super().sizeHint()
        metrics = self.fontMetrics()
        current = metrics.size(Qt.TextShowMnemonic, self.text())
        extents = [metrics.size(Qt.TextShowMnemonic, text) for text in self._labels]
        size.setWidth(size.width() + max(0, max(s.width() for s in extents) - current.width()))
        size.setHeight(size.height() + max(0, max(s.height() for s in extents) - current.height()))
        return size

    def minimumSizeHint(self):
        return self.sizeHint()


class OutputValueLabel(QLabel):
    """Reserve a numeric readout's configured range, including proportional digits."""
    def set_range(self, low, high, unit):
        self._range = (low, high, unit)
        self.updateGeometry()

    def sizeHint(self):
        size = super().sizeHint()
        if not hasattr(self, "_range"):
            return size
        low, high, unit = self._range
        fm = self.fontMetrics()
        widest = max("0123456789", key=fm.horizontalAdvance)
        labels = [f"{value:.1f} {unit}" for value in (low, high, 0)]
        labels = ["".join(widest if c.isdigit() else c for c in text) for text in labels]
        def extent(text):
            return fm.boundingRect(QRect(0, 0, 100000, 100000), Qt.TextExpandTabs, text).width()
        width = max(extent(text) for text in labels)
        size.setWidth(size.width() + max(0, width - extent(self.text())))
        return size

    def minimumSizeHint(self):
        return self.sizeHint()


def fmt_value(v, unit: str = "", digits: int = 4) -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "—"
    a = abs(v)
    if a >= 1e5 or (0 < a < 1e-3):
        s = f"{v:.3e}"
    else:
        dec = max(0, digits - (int(math.floor(math.log10(a))) + 1 if a >= 1 else 1))
        s = f"{v:.{dec}f}"
    return f"{s} {unit}".strip()


def fmt_si(v: float, unit: str, digits: int = 3) -> tuple[str, str]:
    """Value and prefixed unit, e.g. 1.2e9 Ω -> ('1.20', 'GΩ')."""
    if v is None or not math.isfinite(v):
        return "—", unit
    prefixes = [(1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "µ"),
                (1e-9, "n"), (1e-12, "p"), (1e-15, "f")]
    a = abs(v)
    for f, p in prefixes:
        if a >= f:
            x = v / f
            dec = max(0, digits - len(str(int(abs(x)))))
            return f"{x:.{dec}f}", p + unit
    return f"{v:.{digits}g}", unit


def fmt_duration(seconds: float) -> str:
    if seconds is None or not math.isfinite(seconds):
        return "—"
    m, s = divmod(max(0.0, seconds), 60)
    h, m = divmod(int(m), 60)
    return f"{h}:{m:02d}:{s:04.1f}" if h else f"{m:02d}:{s:04.1f}"


def fmt_bytes(n) -> str:
    if n is None:
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def spin(value=0.0, lo=-1e6, hi=1e6, decimals=2, suffix="", step=1.0, width=None) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(decimals)
    s.setSingleStep(step)
    s.setValue(value)
    s.setKeyboardTracking(False)
    s.setAccelerated(True)
    s.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    if suffix:
        s.setSuffix(f" {suffix}")
    if width:
        s.setMinimumWidth(width)
    return s


def ispin(value=1, lo=0, hi=1_000_000, suffix="") -> QSpinBox:
    s = QSpinBox()
    s.setRange(lo, hi)
    s.setValue(value)
    s.setKeyboardTracking(False)
    s.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    if suffix:
        s.setSuffix(f" {suffix}")
    return s


def label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    l = QLabel(text)
    if name:
        l.setObjectName(name)
    l.setWordWrap(wrap)
    return l


def pill(text: str, state: str = "idle") -> QLabel:
    l = QLabel(text)
    l.setObjectName("pill")
    set_state(l, state)
    return l


def set_state(widget, state: str) -> None:
    if widget.property("state") != state:
        widget.setProperty("state", state)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.updateGeometry()


def hline() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.HLine)
    f.setFrameShadow(QFrame.Plain)
    f.setStyleSheet("color: palette(mid);")
    f.setFixedHeight(1)
    return f


def row(*widgets, spacing: int = 6, stretch_last: bool = False, margins=(0, 0, 0, 0)) -> QWidget:
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    for x in widgets:
        if x is None:
            lay.addStretch(1)
        elif isinstance(x, int):
            lay.addSpacing(x)
        else:
            lay.addWidget(x)
    if stretch_last:
        lay.addStretch(1)
    return w


def expanding(widget):
    widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    return widget


# ---------------------------------------------------------------------------
# Cards (white panel with a tinted header strip) and small helpers
# ---------------------------------------------------------------------------
from PySide6.QtWidgets import QToolButton as _QToolButton, QVBoxLayout as _QVBoxLayout  # noqa: E402


class Card(QFrame):
    def __init__(self, title: str, parent=None, margins=(10, 8, 10, 10), spacing=6):
        super().__init__(parent)
        self.setObjectName("card")
        outer = _QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.header = QWidget(objectName="cardHeader")
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(10, 4, 6, 4)
        hl.setSpacing(4)
        self.title = QLabel(title, objectName="cardTitle")
        hl.addWidget(self.title)
        hl.addStretch(1)
        self._hl = hl
        outer.addWidget(self.header)
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        self.body = _QVBoxLayout(body)
        self.body.setContentsMargins(*margins)
        self.body.setSpacing(spacing)
        outer.addWidget(body, 1)

    def add_tool(self, icn, tooltip: str, callback=None, checkable=False):
        b = _QToolButton()
        b.setObjectName("flat")
        b.setIcon(icn)
        b.setToolTip(tooltip)
        b.setCheckable(checkable)
        b.setAutoRaise(True)
        if callback:
            b.clicked.connect(callback)
        self._hl.addWidget(b)
        return b

    def add_header_widget(self, w):
        self._hl.insertWidget(1, w)
        return w


def caption(text: str) -> QLabel:
    return QLabel(text, objectName="caption")


def vsep() -> QFrame:
    f = QFrame(objectName="vsep")
    f.setFixedWidth(1)
    return f


def mini_plot(theme, width=130, height=78):
    import pyqtgraph as pg
    w = pg.PlotWidget()
    w.setFixedSize(width, height)
    w.setBackground(theme["surface"])
    w.setMouseEnabled(False, False)
    w.hideButtons()
    w.setMenuEnabled(False)
    pi = w.getPlotItem()
    pi.hideAxis("bottom")
    ax = pi.getAxis("left")
    ax.setWidth(30)
    ax.setPen(pg.mkPen(theme["border_strong"]))
    ax.setTextPen(pg.mkPen(theme["plot_fg"]))
    from PySide6.QtGui import QFont as _QFont
    f = _QFont()
    f.setPointSizeF(max(7.0, f.pointSizeF() - 3))
    ax.setTickFont(f)
    pen = pg.mkPen(theme["accent"], width=1)
    pen.setCosmetic(True)
    w.curve = w.plot([], [], pen=pen)
    return w
