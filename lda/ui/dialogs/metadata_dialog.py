"""Experiment metadata and file-naming settings."""
from __future__ import annotations

from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
                               QLineEdit, QListWidget, QPushButton, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from ...storage.metadata import GROUP_LABELS, METADATA_SCHEMA
from ..widgets.common import label


class MetadataDialog(QDialog):
    def __init__(self, ws, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Experiment metadata")
        self.resize(620, 520)
        self.ws = ws
        em = ws.experiment
        md = em.snapshot()
        self.fields = {}
        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        for group in ("experiment", "pipette"):
            tabs.addTab(self._group_page([group], md), GROUP_LABELS[group])
        tabs.addTab(self._group_page(["electrolyte", "lipid", "peptide"], md), "Solutions")

        self.custom = QTableWidget(0, 2)
        self.custom.setHorizontalHeaderLabels(["Field", "Value"])
        self.custom.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.custom.verticalHeader().setVisible(False)
        for k, v in md.get("custom", {}).items():
            self._custom_row(k, v)
        add, rem = QPushButton("Add field"), QPushButton("Remove")
        add.clicked.connect(lambda: self._custom_row("", ""))
        rem.clicked.connect(lambda: self.custom.removeRow(self.custom.currentRow()))
        cw = QWidget()
        cl = QVBoxLayout(cw)
        cl.addWidget(self.custom)
        b = QHBoxLayout()
        b.addWidget(add)
        b.addWidget(rem)
        b.addStretch(1)
        cl.addLayout(b)
        tabs.addTab(cw, "Custom")

        fw = QWidget()
        ff = QFormLayout(fw)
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
        self.types.setMaximumHeight(110)
        reset = QPushButton("Reset counter of selected type")
        reset.clicked.connect(self._reset_counter)
        tb = QHBoxLayout()
        addt, remt = QPushButton("Add type"), QPushButton("Remove type")
        self.new_type = QLineEdit()
        self.new_type.setPlaceholderText("e.g. CV")
        addt.clicked.connect(self._add_type)
        remt.clicked.connect(lambda: self.types.takeItem(self.types.currentRow()))
        tb.addWidget(self.new_type)
        tb.addWidget(addt)
        tb.addWidget(remt)
        ff.addRow("Data folder", rr)
        ff.addRow("Folder pattern", self.folder_pattern)
        ff.addRow("File pattern", self.file_pattern)
        ff.addRow("", label("Placeholders: {experiment} {pipette:02d} {trial} {n:03d}. Existing files are never "
                            "overwritten; the next free number is used.", "faint", wrap=True))
        ff.addRow("Trial types", self.types)
        ff.addRow("", tb)
        ff.addRow("", reset)
        self.counter_note = label("", "muted")
        ff.addRow("", self.counter_note)
        tabs.addTab(fw, "Files")
        tabs.setCurrentWidget(cw)

        note = label("Each recording stores a snapshot of these values. Changes made while monitoring are "
                     "logged as events with their sample index.", "faint", wrap=True)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        ok = bb.addButton("Save", QDialogButtonBox.AcceptRole)
        ok.setObjectName("primary")
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs, 1)
        lay.addWidget(note)
        lay.addWidget(bb)

    def _group_page(self, groups, md):
        w = QWidget()
        f = QFormLayout(w)
        f.setVerticalSpacing(8)
        for g in groups:
            if len(groups) > 1:
                f.addRow(label(GROUP_LABELS[g], "section"))
            for key, lbl, _inherit in METADATA_SCHEMA[g]:
                e = QLineEdit(str(md.get(g, {}).get(key, "")))
                self.fields[(g, key)] = e
                f.addRow(lbl, e)
        return w

    def _custom_row(self, k, v):
        r = self.custom.rowCount()
        self.custom.insertRow(r)
        self.custom.setItem(r, 0, QTableWidgetItem(str(k)))
        self.custom.setItem(r, 1, QTableWidgetItem(str(v)))

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Data folder", self.root.text())
        if d:
            self.root.setText(d)

    def _add_type(self):
        t = self.new_type.text().strip()
        if t and not self.types.findItems(t, 0):
            self.types.addItem(t)
        self.new_type.clear()

    def _reset_counter(self):
        it = self.types.currentItem()
        if it:
            self.ws.experiment.reset_counter(it.text())
            self.counter_note.setText(f"{it.text()} will restart at the lowest free number.")

    def _accept(self):
        em = self.ws.experiment
        md = em.snapshot()
        for (g, k), e in self.fields.items():
            v = e.text().strip()
            if g == "pipette" and k == "number":
                try:
                    v = int(v)
                except ValueError:
                    v = em.pipette
            md[g][k] = v
        custom = {}
        for r in range(self.custom.rowCount()):
            k = self.custom.item(r, 0).text().strip() if self.custom.item(r, 0) else ""
            if k:
                custom[k] = self.custom.item(r, 1).text() if self.custom.item(r, 1) else ""
        md["custom"] = custom
        from pathlib import Path
        em.data_root = Path(self.root.text().strip() or em.data_root)
        try:
            em.set_patterns(self.folder_pattern.text().strip() or em.folder_pattern,
                            self.file_pattern.text().strip() or em.file_pattern)
        except ValueError as exc:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "File naming", str(exc))
            return
        types = [self.types.item(i).text() for i in range(self.types.count())]
        em.trial_types = types or em.trial_types
        em.update(md, self.ws.sample_index if self.ws.monitoring else None)
        self.accept()
