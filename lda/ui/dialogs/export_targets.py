"""Backup locations for the active acquisition mode."""
from dataclasses import asdict, replace
import json
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget)

from ...storage.export_sources import Layout
from ...storage.export_targets import Location, Target
from ...storage.report_files import safe_name


def key(em):
    return "data/export_targets2_" + ("sim" if em.simulated else "real")


def save_targets(settings, em, rows):
    settings.setValue(key(em), json.dumps([asdict(t) for t in rows], ensure_ascii=False))


def needs_review(settings, em):
    return bool(settings and settings.value(key(em) + "_review", False, type=bool))


def targets(settings, em):
    if settings is None:
        return []
    # alpha.16 still reads the original key on rollback. An empty new list is intentional.
    legacy = "data/export_targets_" + ("sim" if em.simulated else "real")
    raw = json.loads(settings.value(key(em) if settings.contains(key(em)) else legacy) or "[]")
    layout = Layout(em.data_root.absolute(), em.media_index().parent.parent)
    rows = [Target.load(row, layout) for row in raw]
    if any("data" not in row for row in raw):
        settings.setValue(key(em) + "_review", True)
        save_targets(settings, em, rows)
    return rows


class BackupCard(QFrame):
    def __init__(self, editor, target, name):
        super().__init__()
        self.editor = editor
        self.target = target
        self.id = target.id if target else uuid4().hex
        self.setFrameShape(QFrame.StyledPanel)
        body = QVBoxLayout(self)
        header = QHBoxLayout()
        self.name = QCheckBox(name)
        self.name.setChecked(target.checked if target else True)
        header.addWidget(self.name, 1)
        header.addWidget(QPushButton("Rename…", clicked=self.rename))
        header.addWidget(QPushButton("Remove", clicked=lambda: editor.remove(self)))
        body.addLayout(header)
        self.fields = []
        self.reselected = set()
        for caption in ("Experiment data goes to", "Photos go to"):
            row = QHBoxLayout()
            row.addWidget(QLabel(caption))
            field = QLineEdit()
            self.fields.append(field)
            row.addWidget(field, 1)
            browse = QPushButton("Browse…")
            browse.clicked.connect(lambda checked=False, f=field: self.browse(f))
            row.addWidget(browse)
            body.addLayout(row)
        self.example = QLabel(wordWrap=True, textFormat=Qt.PlainText)
        body.addWidget(self.example)
        self.offline = ""
        if target:
            try:
                self.target = target.relocated()
            except (OSError, ValueError) as exc:
                self.offline = f"{exc} This location will be skipped."
            if not target.needs_selection:
                for field, loc in zip(self.fields, (self.target.data, self.target.photos)):
                    field.setText(str(loc.path))
        for field in self.fields:
            field.textChanged.connect(self.preview)
        self.preview()

    def rename(self):
        name, ok = QInputDialog.getText(self, "Rename backup location", "Name", text=self.name.text())
        if ok and name.strip():
            self.name.setText(name.strip())

    def browse(self, field):
        path = QFileDialog.getExistingDirectory(self, "Select final folder", field.text())
        if path:
            self.reselected.add(field)
            self.offline = ""
            field.setText(path)
            self.preview()

    def preview(self):
        data, photos = (f.text().strip() for f in self.fields)
        name, relative = self.editor.example
        self.example.setText(self.offline or (
            f"Example: experiment {name} → {Path(data) / relative} · Photos → {Path(photos) / safe_name(name)}"
            if data and photos else "Choose both folders. Saving creates an ID marker in each new location."))

    def value(self):
        if self.target and self.target.needs_selection and not any(f.text().strip() for f in self.fields):
            return replace(self.target, name=self.name.text(), checked=self.name.isChecked())
        locations = []
        for field, old in zip(self.fields, (self.target.data, self.target.photos) if self.target else (None, None)):
            path = Path(field.text().strip())
            if old and not self.target.needs_selection and old.path == path and field not in self.reselected:
                locations.append(old)
            elif not path.is_absolute() or not path.is_dir():
                field.setFocus()
                raise ValueError("Select an existing absolute folder for data and for photos.")
            else:
                locations.append(Location.select(path, self.name.text(), create=False))
        if locations[0].path == locations[1].path:
            raise ValueError("Choose different folders for data and photos.")
        return Target(self.name.text(), self.id, *locations, self.name.isChecked())


class TargetEditor(QWidget):
    def __init__(self, dialog, settings):
        super().__init__()
        self.dialog = dialog
        self.settings = settings
        self.em = dialog.ws.experiment
        self.cards = []
        try:
            folder = self.em.report_root(self.em._base_folder()).name
        except (ValueError, KeyError, IndexError):
            folder = safe_name(self.em.experiment_id)
        self.example = (self.em.experiment_id, folder)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(0, 0, 0, 0)
        rows = targets(settings, self.em)
        self.review = QWidget()
        notice = QHBoxLayout(self.review)
        notice.addWidget(QLabel("Check both folders for each old backup location. "
                                "Reselect them if automatic conversion failed.", wordWrap=True))
        notice.addWidget(QPushButton("Got it", clicked=self.dismiss))
        self.body.addWidget(self.review)
        self.review.setVisible(needs_review(settings, self.em))
        self.body.addWidget(QPushButton("Add backup location…", clicked=self.add))
        self.body.addWidget(QLabel("Ticked locations are selected by default when you open Export.", wordWrap=True))
        for target in rows:
            self._insert(target, target.name)

    def dismiss(self):
        self.review.hide()
        self.settings.setValue(key(self.em) + "_review", False)

    def _insert(self, target, name):
        card = BackupCard(self, target, name)
        self.cards.append(card)
        self.body.insertWidget(len(self.cards), card)
        return card

    def add(self):
        name, ok = QInputDialog.getText(self, "Add backup location", "Name")
        if ok and name.strip():
            self._insert(None, name.strip()).fields[0].setFocus()

    def remove(self, card):
        self.cards.remove(card)
        self.body.removeWidget(card)
        card.deleteLater()

    def focus_target(self, target_id, example):
        self.dialog.nav.setCurrentRow(self.dialog.nav.count() - 1)
        for card in self.cards:
            if example:
                self.example = example
                card.preview()
            if card.id == target_id:
                card.fields[0].setFocus()

    def replacements(self):
        # A card keeps its ID even when either folder changes.
        return {}

    def save(self):
        if self.settings is not None:
            rows = [card.value() for card in self.cards]
            pairs = [(t.data.path, t.photos.path) for t in rows if not t.needs_selection]
            if len(set(pairs)) != len(pairs):
                raise ValueError("This backup location is already listed.")
            # Only new folders need markers. Validate every card before the first write.
            def marked(location):
                return location if location.id else Location.select(location.path, location.name)

            save_targets(self.settings, self.em, [replace(t, data=marked(t.data), photos=marked(t.photos))
                                                  for t in rows])
