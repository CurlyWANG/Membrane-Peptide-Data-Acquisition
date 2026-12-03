"""Settings: appearance, data folder, file naming and trial types."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLineEdit, QListWidget, QPushButton, QVBoxLayout)

from ...hardware.sicm_link import CAPTURE_PERIODS
from ..widgets.common import label


class SettingsDialog(QDialog):
    def __init__(self, ws, theme_name: str, parent=None, *, capture_ms=200, panel_ms=200):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.resize(560, 460)
        self.ws = ws
        em = ws.experiment
        f = QFormLayout()
        f.setVerticalSpacing(8)
        self.theme = QComboBox()
        self.theme.addItem("Light", "light")
        self.theme.addItem("Dark", "dark")
        self.theme.setCurrentIndex(max(0, self.theme.findData(theme_name)))
        self.root = QLineEdit(str(em.data_root))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        rr = QHBoxLayout()
        rr.addWidget(self.root, 1)
        rr.addWidget(browse)
        self.folder_pattern = QLineEdit(em.folder_pattern)
        self.file_pattern = QLineEdit(em.file_pattern)
        self.types = QListWidget()
        self.types.addItems(em.trial_types)
        self.types.setMaximumHeight(120)
        self.new_type = QLineEdit()
        self.new_type.setPlaceholderText("New type, e.g. CV")
        add, rem = QPushButton("Add"), QPushButton("Remove")
        add.clicked.connect(self._add_type)
        rem.clicked.connect(lambda: self.types.takeItem(self.types.currentRow()))
        tb = QHBoxLayout()
        tb.addWidget(self.new_type, 1)
        tb.addWidget(add)
        tb.addWidget(rem)
        f.addRow("Theme", self.theme)
        self.capture_period = QComboBox()
        self.panel_period = QComboBox()
        for combo, periods, current in ((self.capture_period, CAPTURE_PERIODS, capture_ms),
                                        (self.panel_period, (500, 200, 100, 50), panel_ms)):
            for ms in periods:
                combo.addItem(f"{1000/ms:g} Hz  ({ms} ms)", ms)
            combo.setCurrentIndex(combo.findData(current))
        f.addRow("SICM position capture target", self.capture_period)
        f.addRow("Measured Values refresh", self.panel_period)
        f.addRow("", label("Network reader capture and panel repaint are independent of the DAQ sample rate.",
                           "faint", wrap=True))
        f.addRow(label("Data", "section"))
        f.addRow("Data folder", rr)
        f.addRow("Folder pattern", self.folder_pattern)
        f.addRow("File pattern", self.file_pattern)
        f.addRow("", label("Placeholders: {experiment} {pipette:02d} {trial} {n:03d}. Existing files are never "
                           "overwritten. Simulated recordings get a -SIM suffix.", "faint", wrap=True))
        f.addRow("Trial types", self.types)
        f.addRow("", tb)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        ok = bb.addButton("Save", QDialogButtonBox.AcceptRole)
        ok.setObjectName("primary")
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(f)
        lay.addStretch(1)
        lay.addWidget(bb)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Data folder", self.root.text())
        if d:
            self.root.setText(d)

    def _add_type(self):
        t = self.new_type.text().strip()
        if t and not self.types.findItems(t, 0):
            self.types.addItem(t)
        self.new_type.clear()

    def _accept(self):
        from PySide6.QtWidgets import QMessageBox
        em = self.ws.experiment
        try:
            em.set_patterns(self.folder_pattern.text().strip() or em.folder_pattern,
                            self.file_pattern.text().strip() or em.file_pattern)
        except ValueError as exc:
            QMessageBox.warning(self, "Settings", str(exc))
            return
        em.data_root = Path(self.root.text().strip() or em.data_root)
        types = [self.types.item(i).text() for i in range(self.types.count())]
        em.trial_types = types or em.trial_types
        if self.ws.trial_type not in em.trial_types:
            self.ws.trial_type = em.trial_types[0]
        self.theme_name = self.theme.currentData()
        self.accept()
