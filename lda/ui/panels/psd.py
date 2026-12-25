"""Live Welch power spectral density of a calibrated acquisition input."""
import json
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget, QPushButton, QMessageBox
from ...analysis.psd import export_check, noise_protocol, spectrum
from ..widgets.common import ComboBox
from ..widgets.psd_plot import PsdPlot
from ..dialogs.psd_history import NoiseHistoryDialog
from ..dialogs.psd_groups import NoiseGroupsDialog


class PsdTab(QWidget):
    def __init__(self, ws, theme, settings):
        super().__init__()
        self.ws = ws
        self.settings = settings
        self.groups = json.loads(settings.value("psd/groups", "[[0,10],[150,10],[-150,10]]"))
        self.settle = settings.value("psd/settle", 1.0, type=float)
        self.pending = None
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="PSD")
        self.future = None
        self.last_key = None
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.channel_label = QLabel("PSD", objectName="cardTitle")
        bar.addWidget(self.channel_label)
        self.channel = ComboBox()
        bar.addWidget(self.channel)
        bar.addStretch()
        self.start = QPushButton("Noise check…", clicked=self.edit_groups)
        self.stop = QPushButton("Stop check", clicked=self.stop_check)
        action_width = max(self.start.sizeHint().width(), self.stop.sizeHint().width())
        self.start.setFixedWidth(action_width)
        self.stop.setFixedWidth(action_width)
        self.stop.hide()
        bar.addWidget(self.start)
        bar.addWidget(self.stop)
        bar.addWidget(QPushButton("Compare…", clicked=self.compare))
        self.channel.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.channel.setMinimumContentsLength(3)
        layout.addLayout(bar)
        self.stage = settings.value("psd/stage", "Membrane baseline")
        self.segment = settings.value("psd/segment", 4096, type=int)
        self.latest = None
        self.export_timer = QTimer(self, interval=250, timeout=self.finish_export)
        self.plot = PsdPlot(background=theme["plot_bg"])
        self.plot.setLabel("bottom", "Frequency (Hz)")
        self.plot.showGrid(x=True, y=True, alpha=0.18)
        self.curve = self.plot.plot(pen=pg.mkPen(theme["accent"], width=1))
        self.curve.sigPlotChanged.connect(self.plot.refresh_cursor)
        self.plot.setLogMode(x=True, y=True)
        for side in ("left", "bottom"):
            self.plot.getAxis(side).setTextPen(theme["plot_fg"])
            self.plot.getAxis(side).enableAutoSIPrefix(False)
        self.plot.getAxis("bottom").setTicks([[(i, text) for i, text in enumerate(("1", "10", "100", "1k", "10k", "100k"))]])
        self.filter_line = pg.InfiniteLine(angle=90, pen=pg.mkPen(theme["armed"], style=Qt.DashLine))
        self.plot.addItem(self.filter_line, ignoreBounds=True)
        self.filter_line.hide()
        layout.addWidget(self.plot, 1)
        self.status = QLabel(objectName="muted")
        self.status.setWordWrap(True)
        self.check_status = QLabel(objectName="muted")
        self.check_status.setWordWrap(True)
        self.check_status.hide()
        layout.addWidget(self.status)
        layout.addWidget(self.check_status)
        self.timer = QTimer(self, interval=500, timeout=self.refresh)
        self.channel.currentIndexChanged.connect(self._channel_changed)

    def compare(self):
        NoiseHistoryDialog(self.ws.experiment.data_root, self.latest, self.settings, self).exec()

    def edit_groups(self):
        dlg = NoiseGroupsDialog(self.groups, self.settle, self.stage, self.segment, self)
        if dlg.exec():
            self.groups, self.settle = dlg.groups(), dlg.settle.value()
            self.stage = dlg.stage.currentText()
            self.segment = int(dlg.segment.currentText())
            self.settings.setValue("psd/groups", json.dumps(self.groups))
            self.settings.setValue("psd/settle", self.settle)
            self.settings.setValue("psd/stage", self.stage)
            self.settings.setValue("psd/segment", self.segment)
            self.last_key = None
            self.refresh()
            if dlg.run_requested:
                self.start_check()

    def start_check(self):
        ws = self.ws
        c = ws.profile.channel(self.channel.currentData())
        command = ws.profile.channel(ws.profile.amplifier.command_channel)
        try:
            if not c or not c.record:
                raise ValueError("Enable recording for the selected input first.")
            if not command or command.unit != "mV":
                raise ValueError("Configure a voltage command output in mV first.")
            if ws.recording.active:
                raise ValueError("Finish the active recording before starting a noise check.")
            if any(round(d * ws.profile.sample_rate) < 64 for _, d in self.groups):
                raise ValueError("Each group needs at least 64 samples.")
            proto = noise_protocol(command.id, self.groups, self.settle)
            ws.run_protocol(proto)
        except Exception as exc:
            QMessageBox.warning(self, "Noise check", str(exc))
            return
        run = ws.protocols.run
        self.pending = (run, c.id, tuple(self.groups), self.settle, self.stage)
        self.start.hide()
        self.stop.show()
        self.check_status.show()
        self.status.hide()
        self.stop.setEnabled(True)
        self.check_status.setText(f"Recording {len(self.groups)} groups · {run.recording_name}")

    def stop_check(self):
        if self.pending and self.ws.protocols.run is self.pending[0]:
            self.ws.stop_protocol()

    def recording_finished(self, session):
        if not self.pending or self.pending[0].session is not session:
            return
        args = self.pending
        self.pending = None
        self.stop.setEnabled(False)
        self.check_status.setText("Calculating group spectra…")
        self.future = self.worker.submit(export_check, session.path, *args)
        self.export_timer.start()

    def finish_export(self):
        if not self.future.done():
            return
        self.export_timer.stop()
        try:
            path = self.future.result()
            self.latest = path / "groups.json"
            self.check_status.setText(f"Saved group spectra · PSD/{path.name}")
        except Exception as exc:
            self.check_status.setText(f"Group spectra not saved · {exc}")
        self.start.setEnabled(True)
        self.stop.hide()
        self.start.show()
        self.status.show()

    def configure(self, profile):
        previous = self.channel.currentData()
        inputs = profile.inputs()
        self.channel.blockSignals(True)
        self.channel.clear()
        for c in inputs:
            self.channel.addItem(f"{c.physical.upper()} · {c.unit}", c.id)
            self.channel.setItemData(self.channel.count() - 1, c.name, Qt.ToolTipRole)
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
        self.plot.refresh_cursor()
        c = self.ws.profile.channel(self.channel.currentData())
        if c:
            self.curve.setPen(pg.mkPen(c.color, width=1))
        self.plot.unit = c.unit if c else ""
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
            self.plot.refresh_cursor()
            self.last_key = None
            self.status.setText("No input channels" if row < 0 else "Start monitoring to view the spectrum")
            return
        rate = self.ws.profile.sample_rate
        end = ring.end
        if self.pending:
            run, _, groups, settle, _ = self.pending
            if run.start_sample is not None:
                elapsed = end - run.start_sample
                for i, (voltage, seconds) in enumerate(groups, 1):
                    elapsed -= round(settle * rate)
                    if elapsed < round(seconds * rate):
                        phase = "Settling" if elapsed < 0 else f"{elapsed / rate:.1f} / {seconds:g} s"
                        self.check_status.setText(f"Group {i}/{len(groups)} · {voltage:+g} mV · {phase}")
                        break
                    elapsed -= round(seconds * rate)
        key = (id(ring), end, row)
        if self.last_key == key:
            return
        self.last_key = key
        start, raw = ring.get(end - min(round(2 * rate), 131072), end)
        c = self.ws.profile.inputs()[row]
        samples = self.ws.to_physical(c, raw[row], start)
        if samples.size < 64 or not np.isfinite(samples).all():
            self.curve.clear()
            self.plot.refresh_cursor()
            self.status.setText("Waiting for a continuous window of valid samples")
            return
        segment = min(self.segment, samples.size)
        freq, power, count = spectrum(samples, rate, segment)
        valid = (freq > 0) & (power > 0)
        self.curve.setData(freq[valid], power[valid])
        cutoff = self.ws.profile.amplifier.filter_khz * 1000
        self.filter_line.setVisible(0 < cutoff < rate / 2)
        if cutoff > 0:
            self.filter_line.setPos(np.log10(cutoff))
            self.filter_line.setToolTip(f"{cutoff/1000:g} kHz filter")
        band = valid & (freq >= 1) & (freq <= min(cutoff, 0.4 * rate))
        if band.any():
            bounds = np.log10(power[band])
            self.plot.setYRange(bounds.min() - .1, bounds.max() + .1, padding=.02)
            rms = np.sqrt(np.sum(power[band]) * rate / segment)
            self.status.setText(f"RMS 1 Hz–{min(cutoff, .4 * rate)/1000:g} kHz   {rms:.2f} {c.unit}")
        else:
            self.status.setText("No AC power in the display band")
        self.status.setToolTip(f"Welch · {samples.size / rate:.2f} s · Δf {rate / segment:.2f} Hz · {count} segments")
