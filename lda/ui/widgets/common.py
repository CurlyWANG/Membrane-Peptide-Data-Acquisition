"""Small shared widgets and formatting helpers."""
from __future__ import annotations

import math

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRect, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPalette
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QSpinBox, QStackedWidget, QWidget)


class ControlTile(QFrame):
    """Give a strip button the surrounding caption and padding as additional hit area.

    The whole tile answers the pointer: while its button can be pressed the tile fades to a
    tint under the mouse, deepens while held down and shows the hand cursor. A disabled
    button leaves the tile inert, so the feedback always means "a click here does something".
    The tint is the button's own colour (green Monitor, red Record, ...), so the feedback also
    says which action is under the pointer.
    """
    HOVER, PRESSED = 0.10, 0.22     # opacity of the tint laid over the tile
    FADE_MS = 130

    def __init__(self, control, tint=None):
        super().__init__(objectName="controlTile")
        self.control = control
        self.tint = QColor(tint) if tint else None      # None: the text colour of the current theme
        self._pressed_button = None
        self._hovered = False
        self._level = 0.0
        self._target = 0.0
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(self.FADE_MS)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self._fade.valueChanged.connect(self._set_level)
        stacked = isinstance(control, QStackedWidget)
        for button in ([control.widget(i) for i in range(control.count())] if stacked else [control]):
            button.installEventFilter(self)             # enabled / disabled
            button.pressed.connect(self._refresh)
            button.released.connect(self._refresh)
        if stacked:
            control.currentChanged.connect(self._refresh)
        self._refresh()

    def _button(self):
        if isinstance(self.control, QStackedWidget):
            return self.control.currentWidget()
        return self.control

    # ---- pointer feedback --------------------------------------------------
    @property
    def feedback(self) -> float:
        """Opacity the tile is fading to: 0 idle or disabled, HOVER under the pointer, PRESSED held down."""
        return self._target

    def _set_level(self, value):
        self._level = float(value)
        self.update()

    def _refresh(self, *_):
        button = self._button()
        active = button is not None and button.isEnabled()
        if active:
            self.setCursor(Qt.PointingHandCursor)
        else:
            self.unsetCursor()
        if not active or not self._hovered:
            target = 0.0
        elif button.isDown() or self._pressed_button is button:
            target = self.PRESSED
        else:
            target = self.HOVER
        if target == self._target:
            return
        self._target = target
        self._fade.stop()
        self._fade.setStartValue(self._level)
        self._fade.setEndValue(target)
        self._fade.start()

    def event(self, event):
        if event.type() == QEvent.Enter:
            self._hovered = True
            self._refresh()
        elif event.type() == QEvent.Leave:
            self._hovered = False
            self._refresh()
        return super().event(event)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.EnabledChange:
            self._refresh()
        return False

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._level <= 0.001:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = QColor(self.tint or self.palette().color(QPalette.WindowText))
        color.setAlphaF(self._level)
        rect = QRectF(self.rect())
        path = QPainterPath()
        path.setFillRule(Qt.WindingFill)
        edge = self.property("edge")
        if edge in ("first", "last"):
            # Follow the rounded outer corners of the segmented group.
            path.addRoundedRect(rect, 7, 7)
            half = rect.width() / 2
            path.addRect(rect.adjusted(half, 0, 0, 0) if edge == "first" else rect.adjusted(0, 0, -half, 0))
        else:
            path.addRect(rect)
        painter.fillPath(path, color)

    # ---- clicks on the padding and caption -----------------------------------
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            button = self._button()
            self._pressed_button = button if button.isEnabled() else None
            self._refresh()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            super().mouseReleaseEvent(event)
            return
        button, self._pressed_button = self._pressed_button, None
        self._refresh()
        if (button is self._button() and button.isEnabled()
                and self.rect().contains(event.position().toPoint())):
            button.click()
        event.accept()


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


class ReadingLabel(QLabel):
    """A live reading drawn as a bold value plus a lighter unit in a fixed-width column.

    text() stays the plain "value unit" string, so callers and tests are unchanged; only the
    painting splits it so values line up on the right and units line up in their own column.
    """
    UNIT_W = 30
    UNITS = {"mV", "V", "pA", "nA", "µA", "S", "mS", "µS", "nS", "pS", "Ω", "kΩ", "MΩ", "GΩ", "TΩ", "µm", "Hz", "kHz"}

    def _split(self):
        text = self.text()
        value, _, unit = text.rpartition(" ")
        return (value, unit) if value and unit in self.UNITS else (text, "")

    def sizeHint(self):
        size = super().sizeHint()
        return QSize(size.width() + self.UNIT_W, size.height())

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        return QSize(size.width() + self.UNIT_W, size.height())

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter
        value, unit = self._split()
        p = QPainter(self)
        rect = self.contentsRect()
        color = self.palette().color(self.foregroundRole())
        p.setPen(color)
        p.setFont(self.font())
        p.drawText(rect.adjusted(0, 0, -self.UNIT_W - 4, 0), Qt.AlignRight | Qt.AlignVCenter, value)
        if unit:
            small = self.font()
            if small.pixelSize() > 0:
                small.setPixelSize(max(10, round(small.pixelSize() * 0.8)))
            else:
                small.setPointSizeF(max(7.5, small.pointSizeF() * 0.8))
            small.setWeight(small.Weight.Normal)
            p.setFont(small)
            muted = self.palette().color(self.foregroundRole())
            muted.setAlphaF(0.62)
            p.setPen(muted)
            p.drawText(rect.adjusted(rect.width() - self.UNIT_W, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, unit)
        p.end()


class OutputValueLabel(QLabel):
    """Reserve a numeric readout's configured range, including proportional digits."""
    def set_range(self, low, high, unit, prefix=""):
        self._range = (low, high, unit, prefix)
        self.updateGeometry()

    def sizeHint(self):
        size = super().sizeHint()
        if not hasattr(self, "_range"):
            return size
        low, high, unit, prefix = self._range
        fm = self.fontMetrics()
        widest = max("0123456789", key=fm.horizontalAdvance)
        labels = [f"{prefix}{value:.1f} {unit}" for value in (low, high, 0)]
        labels = ["".join(widest if c.isdigit() else c for c in text) for text in labels]
        def extent(text):
            return fm.boundingRect(QRect(0, 0, 100000, 100000), Qt.TextExpandTabs, text).width()
        width = max(extent(text) for text in labels)
        size.setWidth(size.width() + max(0, width - extent(self.text())))
        return size

    def minimumSizeHint(self):
        return self.sizeHint()


def draw_grip(painter, x, cy, color):
    """Six-dot drag handle (2 columns x 3 rows) centred vertically on cy."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    for dx in (0, 4.5):
        for dy in (-4.5, 0, 4.5):
            painter.drawEllipse(QPointF(x + dx, cy + dy), 1.15, 1.15)
    painter.restore()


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


def file_label(name: str) -> str:
    """Recording name as shown on screen, without the .tdms every recording has."""
    return name[:-5] if name.lower().endswith(".tdms") else name


class ComboBox(QComboBox):
    """The wheel never changes the choice, focused or not; the page under it scrolls instead.

    A combo keeps the focus long after it was used, so a focus test would not prevent accidents.
    The open list and the keyboard work as usual.
    """
    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)     # the default lets the wheel itself take the focus

    def setEditable(self, editable):
        super().setEditable(editable)
        self.setFocusPolicy(Qt.StrongFocus)     # Qt resets the policy when a combo becomes editable

    def wheelEvent(self, event):
        event.ignore()


class _FocusedWheel:
    """Number fields follow the wheel only after a click or Tab; otherwise the page scrolls."""
    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class SpinBox(_FocusedWheel, QSpinBox):
    pass


class DoubleSpinBox(_FocusedWheel, QDoubleSpinBox):
    pass


def spin(value=0.0, lo=-1e6, hi=1e6, decimals=2, suffix="", step=1.0, width=None) -> QDoubleSpinBox:
    s = DoubleSpinBox()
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
    s = SpinBox()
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
        body.setObjectName("cardBody")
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
    w.setFixedHeight(height)
    if width is not None:
        w.setFixedWidth(width)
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


class FileListDelegate:
    """Factory for a list delegate that draws a file as name + muted detail line, and groups as headers.

    Items whose text has a newline are files ("name\ndetail"); items without user data are group headers.
    """
    @staticmethod
    def create(theme, parent=None):
        from PySide6.QtGui import QColor, QFont, QPen
        from PySide6.QtWidgets import QStyle, QStyledItemDelegate

        class _Delegate(QStyledItemDelegate):
            def sizeHint(self, option, index):
                size = super().sizeHint(option, index)
                is_file = index.data(Qt.UserRole) is not None
                return QSize(size.width(), 40 if is_file else 28)

            def paint(self, p, option, index):
                p.save()
                r = option.rect
                text = index.data(Qt.DisplayRole) or ""
                is_file = index.data(Qt.UserRole) is not None
                if not is_file:
                    f = QFont(option.font)
                    f.setBold(True)
                    p.setFont(f)
                    p.setPen(QColor(theme["muted"]))
                    p.drawText(r.adjusted(8, 6, -8, 0), Qt.AlignLeft | Qt.AlignVCenter, text)
                    p.restore()
                    return
                selected = bool(option.state & QStyle.State_Selected)
                hover = bool(option.state & QStyle.State_MouseOver)
                if selected or hover:
                    bg = r.adjusted(2, 1, -2, -1)
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(theme["accent_soft"] if selected else theme["surface_alt"]))
                    p.drawRoundedRect(bg, 5, 5)
                    if selected:
                        p.setBrush(QColor(theme["accent"]))
                        p.drawRoundedRect(bg.x(), bg.y() + 4, 3, bg.height() - 8, 1.5, 1.5)
                name, _, detail = text.partition("\n")
                mono = QFont("Consolas")
                mono.setStyleHint(QFont.Monospace)
                mono.setPointSizeF(option.font.pointSizeF() if option.font.pointSizeF() > 0 else 9)
                p.setFont(mono)
                p.setPen(QColor(theme["text"]))
                fm = p.fontMetrics()
                p.drawText(r.adjusted(12, 4, -8, -r.height() // 2), Qt.AlignLeft | Qt.AlignVCenter,
                           fm.elidedText(name, Qt.ElideMiddle, r.width() - 20))
                small = QFont(option.font)
                if small.pointSizeF() > 0:
                    small.setPointSizeF(small.pointSizeF() * 0.88)
                p.setFont(small)
                p.setPen(QColor(theme["muted"]))
                p.drawText(r.adjusted(12, r.height() // 2, -8, -3), Qt.AlignLeft | Qt.AlignVCenter,
                           p.fontMetrics().elidedText(detail, Qt.ElideRight, r.width() - 20))
                p.restore()

        return _Delegate(parent)
