"""Live Welch power spectral density of a calibrated acquisition input."""
import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from scipy.signal import welch


class PsdTab(QWidget):
    def __init__(self, ws, theme):
        super().__init__()
        self.ws = ws
        self.last_key = None
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Input channel"))
        self.channel = QComboBox()
        bar.addWidget(self.channel)
        self.status = QLabel(objectName="muted")
        bar.addWidget(self.status)
        bar.addStretch()
        layout.addLayout(bar)
        self.plot = pg.PlotWidget(background=theme["plot_bg"])
        self.plot.setLabel("bottom", "Frequency (Hz)")
        self.plot.showGrid(x=True, y=True, alpha=0.18)
        self.curve = self.plot.plot(pen=pg.mkPen(theme["accent"], width=1))
        self.plot.setLogMode(x=True, y=True)
        for side in ("left", "bottom"):
            self.plot.getAxis(side).setTextPen(theme["plot_fg"])
            self.plot.getAxis(side).enableAutoSIPrefix(False)
        layout.addWidget(self.plot, 1)
        self.timer = QTimer(self, interval=500, timeout=self.refresh)
        self.channel.currentIndexChanged.connect(self._channel_changed)

    def configure(self, profile):
        previous = self.channel.currentData()
        inputs = profile.inputs()
        self.channel.blockSignals(True)
        self.channel.clear()
        for c in inputs:
            self.channel.addItem(f"{c.name} ({c.unit})", c.id)
        for channel_id in (previous, profile.amplifier.current_channel,
                           next((c.id for c in inputs if c.role == "Current"), None)):
            index = self.channel.findData(channel_id)
            if index >= 0:
                self.channel.setCurrentIndex(index)
                break
        self.channel.blockSignals(False)
        self._channel_changed()

    def _channel_changed(self):
        self.last_key = None
        self.curve.clear()
        c = self.ws.profile.channel(self.channel.currentData())
        self.plot.setLabel("left", f"PSD ({c.unit}²/Hz)" if c else "PSD")
        self.plot.enableAutoRange()
        if self.isVisible():
            self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self):
        ring = self.ws.acquisition.ring
        row = self.channel.currentIndex()
        if not self.ws.monitoring or ring is None or row < 0:
            self.curve.clear()
            self.last_key = None
            self.status.setText("No input channels" if row < 0 else "Start monitoring to view the spectrum")
            return
        rate = self.ws.profile.sample_rate
        end = ring.end
        key = (id(ring), end, row)
        if self.last_key == key:
            return
        self.last_key = key
        _, raw = ring.get(end - min(round(2 * rate), 131072), end)
        c = self.ws.profile.inputs()[row]
        samples = c.to_physical(raw[row])
        if samples.size < 64 or not np.isfinite(samples).all():
            self.curve.clear()
            self.status.setText("Waiting for a continuous window of valid samples")
            return
        segment = min(4096, samples.size)
        freq, power = welch(samples, fs=rate, window="hann", nperseg=segment,
                            noverlap=segment // 2, detrend="constant", scaling="density")
        valid = (freq > 0) & (power > 0)
        self.curve.setData(freq[valid], power[valid])
        self.status.setText(f"Welch · {samples.size / rate:.2f} s · Δf {rate / segment:.2f} Hz"
                            if valid.any() else "No AC power in the current window")
