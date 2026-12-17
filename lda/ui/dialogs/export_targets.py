"""Settings editor for the active acquisition mode."""
from copy import copy
from dataclasses import asdict, replace
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QInputDialog, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)

from ...storage.export_sources import Layout
from ...storage.export_targets import Target


def key(em):
    return "data/export_targets_" + ("sim" if em.simulated else "real")


def targets(settings, em):
    if settings is None:
        return []
    return [Target(**row) for row in json.loads(settings.value(key(em)) or "[]")]


class TargetEditor(QWidget):
    def __init__(self, dialog, settings):
        super().__init__()
        self.dialog = dialog
        self.settings = settings
        self.em = dialog.ws.experiment
        self.rows = targets(settings, self.em)
        self.original_ids = [t.id for t in self.rows]
        self.example = None
        self.list = QListWidget()
        self.list.setMinimumHeight(120)
        self.list.setWordWrap(True)
        self.list.setTextElideMode(Qt.ElideNone)
        self.list.setToolTip("Check targets to select them by default. Selecting a folder creates its ID marker.")
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.addWidget(self.list)
        buttons = QHBoxLayout()
        for title, slot in (("Add…", self.add), ("Rename…", self.rename), ("Browse…", self.browse), ("Remove", self.remove)):
            buttons.addWidget(QPushButton(title, clicked=slot))
        body.addLayout(buttons)
        self.list.itemChanged.connect(self._changed)
        dialog.root.textChanged.connect(self.refresh)
        dialog.media_root.textChanged.connect(self.refresh)
        dialog.folder_pattern.textChanged.connect(self.refresh)
        self.refresh()

    def _changed(self, item):
        i = self.list.row(item)
        self.rows[i] = replace(self.rows[i], checked=item.checkState() == Qt.Checked)

    def focus_target(self, target_id, example):
        self.example = example
        self.refresh()
        self.list.setCurrentRow(next((i for i, t in enumerate(self.rows) if t.id == target_id), 0))
        self.list.setFocus()

    def refresh(self):
        dialog = self.dialog
        data = Path(dialog.root.text().strip() or self.em.data_root).absolute()
        layout = Layout(data, Path(dialog.media_root.text() or dialog.media_root.placeholderText()))
        i = self.list.currentRow()
        self.list.blockSignals(True)
        self.list.clear()
        for target in self.rows:
            try:
                if self.example:
                    name, relative = self.example
                    root = data / relative
                else:
                    em = copy(self.em)
                    em.data_root = data
                    em.folder_pattern = dialog.folder_pattern.text().strip() or em.folder_pattern
                    name, root = em.experiment_id, em.report_root(em._base_folder())
                dest, media = layout.preview(target.folder, root, name)
                preview = f"Experiment → {dest}    Photos → {media}"
            except (ValueError, KeyError, IndexError) as exc:
                preview = str(exc)
            item = QListWidgetItem(f"{target.name}    {target.folder}\n{preview}", self.list)
            item.setToolTip(preview)
            item.setCheckState(Qt.Checked if target.checked else Qt.Unchecked)
        self.list.blockSignals(False)
        self.list.setCurrentRow(max(0, i))

    def add(self):
        name, ok = QInputDialog.getText(self, "Add export target", "Name")
        if ok and name.strip():
            self._select(-1, name.strip())

    def browse(self):
        i = self.list.currentRow()
        if i >= 0:
            self._select(i, self.rows[i].name)

    def _select(self, i, name):
        path = QFileDialog.getExistingDirectory(self, "Select export folder (creates an ID marker)")
        if path:
            try:
                target = Target.select(Path(path), name, i < 0 or self.rows[i].checked)
                if any(t.id == target.id for j, t in enumerate(self.rows) if j != i):
                    raise ValueError("This target is already listed. Choose another folder.")
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Export target", str(exc))
                return
            if i < 0:
                i = len(self.rows)
                self.rows.append(target)
                self.original_ids.append(None)
            else:
                self.rows[i] = target
            self.refresh()
            self.list.setCurrentRow(i)

    def rename(self):
        i = self.list.currentRow()
        if i >= 0:
            name, ok = QInputDialog.getText(self, "Rename export target", "Name", text=self.rows[i].name)
            if ok and name.strip():
                self.rows[i] = replace(self.rows[i], name=name.strip())
                self.refresh()

    def remove(self):
        i = self.list.currentRow()
        if i >= 0:
            self.rows.pop(i)
            self.original_ids.pop(i)
            self.refresh()

    def replacements(self):
        return {old: row.id for old, row in zip(self.original_ids, self.rows) if old and old != row.id}

    def save(self):
        if self.settings is not None:
            self.settings.setValue(key(self.em), json.dumps([asdict(t) for t in self.rows], ensure_ascii=False))
