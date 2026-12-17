"""Shared microscope controls. Only the panel owns camera and recording state."""
import time

from PySide6.QtCore import QEvent, Qt, QSize, QTimer
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (QCheckBox, QComboBox, QLabel, QLineEdit, QPushButton,
                               QProgressBar, QSizePolicy, QToolButton, QWidget)

from ..hardware.cameras.direct_camera.nikon_backend import gain_fields, milliseconds
from ..hardware.cameras.direct_camera.values import NIS_GAIN_TABLE
from .theme import icon

EXPOSURE_ORDER = "short_to_long"
NIS_HINT = "Gain factors from the NIS table, not yet verified on this camera"
LOCKED = "Stop recording first"
STATUS_TEMPLATE = "● REC 99:59:59 · 99.9 fps"


def tabular(widget):
    widget.ensurePolished()
    font = widget.font()
    if hasattr(QFont, "Tag") and hasattr(font, "setFeature"):  # Qt 6.6 only has the width fallback
        font.setFeature(QFont.Tag("tnum"), 1)
        widget.setFont(font)


def reserved_width(widget, template):
    metrics = widget.fontMetrics()
    widest = max("0123456789", key=metrics.horizontalAdvance)
    sample = "".join(widest if c.isdigit() else c for c in template)
    # QLabel's layout rounds glyphs differently from a single advance.
    return max(metrics.horizontalAdvance(sample), metrics.size(Qt.TextSingleLine, sample).width())


def exposure_text(ms):
    return f"{ms:.3g} ms" if ms < 1000 else f"{ms / 1000:.3g} s"


def elapsed(seconds):
    hours, rest = divmod(int(seconds), 3600)
    return (f"{hours}:" if hours else "") + f"{rest // 60:02}:{rest % 60:02}"


class Selector(QComboBox):
    def __init__(self, panel, method):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setStyleSheet("QComboBox { padding: 0 3px; min-height: 22px; font-size: 11px }")
        self.activated.connect(lambda i: panel._configure(method, self.itemData(i)))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange and not self.isEnabled():
            self.hidePopup()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            index = self.currentIndex() + (-1 if delta > 0 else 1)
            if 0 <= index < self.count() and self.itemData(index) is not None:
                self.setCurrentIndex(index)
                self.activated.emit(index)
        event.accept()

    def populate(self, rows, current):
        self.clear()
        for label, value in rows:
            self.addItem(label, value)
            if value is None:
                self.model().item(self.count() - 1).setEnabled(False)
            elif value == current:
                self.setCurrentIndex(self.count() - 1)


class Status(QLabel):
    value = "Disconnected"

    def display(self, text):
        if text.startswith("REC") or "lost" in text or "failed" in text:
            symbol, fg, bg = "●", "#b52a27", "#ffebea"
        elif "paused" in text:
            symbol, fg, bg = "Ⅱ", "#8a5500", "#fff2cd"
        elif text.startswith("Live"):
            symbol, fg, bg = "●", "#126735", "#e4f5ea"
        else:
            symbol, fg, bg = "○", "#44576e", "#e8eef5"
        self.value = text
        self.setText(f"{symbol} {text}")
        if self.property("tone") != fg:
            self.setProperty("tone", fg)
            self.setStyleSheet(f"color:{fg};background:{bg};border:1px solid {fg};"
                               "border-radius:9px;padding:1px 5px;font:bold 11px")
            self.setFixedHeight(20)
            self.setAlignment(Qt.AlignCenter)
            tabular(self)
            self.setFixedWidth(reserved_width(self, STATUS_TEMPLATE) + 14)


class Controls:
    def __init__(self, panel, theme, record):
        self.status = Status()
        self.live = QPushButton("Camera Live", checkable=True)
        self.live.clicked.connect(lambda checked: panel._live_clicked(checked, self.live.window()))
        self.record = QPushButton("Record", objectName="record", checkable=True)
        self.record.clicked.connect(record)
        self.record.setIconSize(QSize(10, 10))
        self.dots = [icon("record", color) for color in ("#949da8", theme["rec"], "#ff958e")]
        self.record.setIcon(self.dots[0])
        self.snapshot = QPushButton("Snapshot (F7)", objectName="primary")
        camera = icon("camera", "#ffffff")
        camera.addPixmap(icon("camera", "#8994a2").pixmap(16), QIcon.Disabled)
        self.snapshot.setIcon(camera)
        self.snapshot.clicked.connect(panel.snapshot)
        for button in (self.live, self.record, self.snapshot):
            button.setFixedHeight(26)
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            button.setStyleSheet("QPushButton {padding:0;min-height:24px;font:bold 11px}"
                                 "QPushButton:disabled {color:#8994a2;background:#edf1f6;border-color:#d5dce5}")
        tabular(self.record)
        self.record_style = self.record.styleSheet()
        self.live.setStyleSheet(self.live.styleSheet() +
                                "QPushButton:checked:enabled {background:#e5f6ea;color:#146332;border:1px solid #8ace9d}")
        self.exposure = Selector(panel, "set_exposure_ms")
        self.gain = Selector(panel, "set_gain")
        self.gain_label = QLabel("Gain")
        self.auto = QCheckBox("Auto")
        self.auto.clicked.connect(lambda checked: panel._configure("set_auto", checked))
        self.cell = QToolButton()
        self.cell.clicked.connect(lambda: panel.choose_cell(self.cell.window()))
        self.cell.setStyleSheet("QToolButton {border:1px solid #c0cedd;border-radius:4px;font-weight:bold;padding:1px}")
        self.cell.setToolTip("Choose the Cell for data, photos and videos.")
        self.pipette = QCheckBox()
        self.pipette.setToolTip("Include the current pipette number in media filenames")
        self.note = QLineEdit()
        self.note.setPlaceholderText("Optional")
        self.note.setClearButtonEnabled(True)

    def readback(self, info):
        ms = info.get("exposure_ms")
        values = set()
        for label, _ in info.get("exposure_options", []):
            try:
                values.add(milliseconds(label))
            except (ValueError, ZeroDivisionError):
                continue
        if ms is not None:
            values.add(ms)
        ordered = sorted(values, reverse=EXPOSURE_ORDER != "short_to_long")
        rows = [(exposure_text(v), v) for v in ordered]
        if ms is None:
            rows.insert(0, (info.get("exposure_display") or "—", None))
        self.exposure.populate(rows, ms)
        self.exposure.setToolTip(info.get("exposure_display") or self.exposure.currentText())
        self.auto.setVisible(info.get("auto_available", False))
        self.auto.setChecked(info.get("auto", False))
        self.exposure.setEnabled(bool(values) and not self.auto.isChecked())

        step = info.get("gain")
        factors = {n: gain_fields(n, label).get("gain_multiplier")
                   for label, n in info.get("gain_options", [])}
        if step is not None:
            factor = info.get("gain_multiplier")
            if factor is None:
                factor = gain_fields(step, info.get("gain_display")).get("gain_multiplier")
            if factor is not None:
                factors[step] = factor
            elif step not in factors:
                factors[step] = None
        limits = info.get("gain_range")
        if limits and step is not None and not info.get("gain_options"):
            for n in range(int(limits[0]), int(limits[1]) + 1):
                factors.setdefault(n, None)
        fallback = limits == [0, 22] and any(v is None for v in factors.values())
        rows = [("NIS table (not yet verified)", None)] if fallback else []
        for n, factor in sorted(factors.items()):
            if factor is None and fallback and 0 <= n <= 22:
                factor = NIS_GAIN_TABLE[n]
            rows.append((f"{factor:.2f}x" if factor is not None else f"Step {n}", n))
        self.gain.populate(rows or [("—", None)], step)
        self.gain.setEnabled(step is not None)
        self.gain_label.setText("Gain ⓘ" if fallback else "Gain")
        self.gain_label.setToolTip(NIS_HINT if fallback else "")
        self.gain.view().setMinimumWidth(194 if fallback else 100)

    def recording(self, seconds):
        active = seconds is not None
        self.record.setChecked(active)
        self.record.setText("REC " + elapsed(seconds) if active else "Record")
        dot = 1 + int(time.monotonic() * 2) % 2 if active else int(self.record.isEnabled())
        if self.record.icon().cacheKey() != self.dots[dot].cacheKey():
            self.record.setIcon(self.dots[dot])
        compact = active and seconds >= 3600 and self.record.width() < 102
        if self.record.property("compact") != compact:
            self.record.setProperty("compact", compact)
            self.record.setStyleSheet(self.record_style + ("QPushButton {font-size:9px}" if compact else ""))
        self.record.setToolTip("Stop recording and save the video" if active else "Record a named MP4")


class Overlay(QWidget):
    """Image-only feedback, outside the pixels used for saving and recording."""
    def __init__(self, parent, panel):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.caption = QLabel(self)
        self.caption.setStyleSheet("background:#172432;color:white;padding:2px;font-size:10px")
        tabular(self.caption)
        self.age_width = max(84, reserved_width(self.caption, "Age 99999 ms") + 6)
        self._caption_key = None
        self.caption.setAlignment(Qt.AlignCenter)
        self.caption.setWordWrap(True)
        self.progress = QProgressBar(self, textVisible=False)
        self.progress.setRange(0, 1000)
        self.flash = QLabel(self)
        self.flash.setStyleSheet("background:transparent;border:2px solid #52b2ff")
        self.flash.hide()
        panel.flash.connect(self.blink)
        self.hide()

    def blink(self):
        self.setGeometry(self.parentWidget().rect())
        self.flash.setGeometry(self.rect())
        self.flash.show()
        self.show()
        QTimer.singleShot(150, self.flash.hide)

    def display(self, text, fraction=None):
        # Keep the exposure bar smooth even when tenths of a second repeat.
        if fraction is not None:
            self.progress.setValue(int(1000 * min(1, fraction)))
        key = text, fraction is not None, self.parentWidget().size()
        if self._caption_key == key:
            return
        self._caption_key = key
        self.setGeometry(self.parentWidget().rect())
        self.caption.setVisible(bool(text))
        self.caption.setAlignment(Qt.AlignRight | Qt.AlignVCenter if text.startswith("Age ") else Qt.AlignCenter)
        if text.startswith(("✓", "Snapshot failed", "Recording stopped", "Video ")):
            text = self.caption.fontMetrics().elidedText(text, Qt.ElideMiddle, max(0, self.width()-9))
        self.caption.setText(text)
        h = 34 if len(text) > self.width() // 6 else 19
        width = min(self.width()-4, self.age_width) if text.startswith("Age ") else self.width()-4
        self.caption.setGeometry(2, self.height()-h-4, width, h)
        self.progress.setVisible(fraction is not None)
        if fraction is not None:
            self.progress.setGeometry(2, self.height()-4, self.width()-4, 3)
        self.show()


class Recovery(QWidget):
    def __init__(self, parent, panel):
        super().__init__(parent)
        self.setStyleSheet("QLabel {color:white;background:transparent;font-size:11px}"
                           "QPushButton {font-size:11px;padding:0;min-height:0}")
        self.message = QLabel(self, alignment=Qt.AlignCenter, wordWrap=True)
        self.reconnect = QPushButton("Reconnect", self)
        self.nis = QPushButton("Use NIS window", self)
        self.retry = QPushButton("Retry release", self)
        self.reconnect.clicked.connect(lambda: panel._live_clicked(True, self.window()))
        self.nis.clicked.connect(lambda: panel.select_source(False))
        self.retry.clicked.connect(panel.retry_release)
        self.hide()

    def display(self, lost, releasing, failed):
        self.setVisible(lost or releasing or failed)
        self.setGeometry(self.parentWidget().rect())
        ready = lost and not releasing and not failed
        self.reconnect.setVisible(ready)
        self.nis.setVisible(ready)
        self.retry.setVisible(failed)
        text = ("Camera release failed" if failed else "Releasing camera…" if releasing else
                "If NIS is live, stop NIS Live before reconnecting.")
        y = max(0, (self.height() - 110) // 2)
        self.message.setGeometry(4, y, self.width()-8, 55)
        self.message.setText(text)
        for b, dy in ((self.reconnect, 57), (self.nis, 84), (self.retry, 57)):
            b.setGeometry((self.width()-132)//2, y+dy, 132, 23)
