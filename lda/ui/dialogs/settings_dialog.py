"""Settings: appearance, data folder, file naming and trial types."""
from __future__ import annotations

from pathlib import Path
from copy import copy

from ...storage.file_manager import validate_patterns

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QScrollArea, QStackedWidget, QWidget, QLineEdit, QListWidget, QPushButton, QVBoxLayout)

from ..widgets.common import label
from .export_targets import TargetEditor


class SettingsDialog(QDialog):
    def __init__(self, ws, theme_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.resize(760, 600)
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
        self.media_root = QLineEdit(em.custom_media_root)
        self.media_root.setReadOnly(True)
        def update_default():
            root = Path(self.root.text().strip() or em.data_root).absolute()
            self.media_root.setPlaceholderText(str(root.parent / (root.name + "-Media")))
        self.root.textChanged.connect(update_default)
        update_default()
        media_row = QHBoxLayout()
        media_row.addWidget(self.media_root, 1)
        media_browse = QPushButton("Browse…")
        media_browse.clicked.connect(self._browse_media)
        media_row.addWidget(media_browse)
        media_default = QPushButton("Use default")
        media_default.clicked.connect(self.media_root.clear)
        media_row.addWidget(media_default)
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

        f.addRow("Data folder", rr)
        f.addRow("Media folder", media_row)
        f.addRow("", label("New photos and videos are archived here by experiment, Cell and pipette.", "faint", wrap=True))
        self.exports = TargetEditor(self, getattr(parent, "settings", None))
        export = QFormLayout()
        export.addRow(self.exports)
        patterns = QHBoxLayout()
        for title, edit in (("Folder pattern", self.folder_pattern), ("File pattern", self.file_pattern)):
            group = QVBoxLayout()
            group.addWidget(label(title, "muted"))
            group.addWidget(edit)
            patterns.addLayout(group, 1)
        f.addRow(patterns)
        tokens = QHBoxLayout()
        for token in ("{experiment}", "{pipette:02d}", "{trial}", "{n:03d}"):
            button = QPushButton(token)
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(lambda checked=False, text=token: self._insert_token(text))
            tokens.addWidget(button)
        f.addRow(tokens)
        self.path_preview = QLabel(objectName="trialStatus")
        self.path_preview.setWordWrap(True)
        f.addRow("Next file", self.path_preview)
        f.addRow("Trial types", self.types)
        f.addRow("", tb)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        ok = bb.addButton("Save", QDialogButtonBox.AcceptRole)
        ok.setObjectName("primary")
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        body = QHBoxLayout()
        nav = QListWidget()
        nav.setFixedWidth(168)
        nav.setObjectName("settingsNav")
        nav.setSpacing(3)
        nav.addItems(["General", "Data & naming", "Display", "Export"])
        pages = QStackedWidget()
        general = QFormLayout()
        general.addRow("Theme", self.theme)
        general.addRow("", label("Applies at the next launch.", "muted"))
        display = QFormLayout()
        self.refresh_ms = QComboBox()
        for ms in (500, 200, 100, 50):
            self.refresh_ms.addItem(f"{ms} ms", ms)
        self.refresh_ms.setCurrentIndex(self.refresh_ms.findData(getattr(parent, "panel_ms", 200)))
        display.addRow("Measured values refresh", self.refresh_ms)
        for form in (general, f, display, export):
            page = QWidget()
            group = QVBoxLayout(page)
            group.addWidget(QLabel(("General", "Data & naming", "Display", "Export")[pages.count()], objectName="pageTitle"))
            group.addLayout(form)
            group.addStretch(1)
            if form in (f, export):
                scroll = QScrollArea()
                scroll.setWidgetResizable(True)
                scroll.setWidget(page)
                page = scroll
            pages.addWidget(page)
        self.nav = nav
        nav.currentRowChanged.connect(pages.setCurrentIndex)
        nav.setCurrentRow(0)
        body.addWidget(nav)
        body.addWidget(pages, 1)
        lay.addLayout(body, 1)

        def preview():
            folder = self.folder_pattern.text().strip() or em.folder_pattern
            filename = self.file_pattern.text().strip() or em.file_pattern
            errors = validate_patterns(folder, filename)
            ok.setEnabled(not errors)
            if errors:
                self.path_preview.setText(" ".join(errors))
                return
            draft = copy(em)
            draft.counters = em.counters.copy()
            draft._folders = em._folders.copy()
            draft.data_root = Path(self.root.text().strip() or em.data_root)
            draft.set_patterns(folder, filename)
            self.path_preview.setText(str(draft.next_file(ws.trial_type)))
        for field in (self.root, self.folder_pattern, self.file_pattern):
            field.textChanged.connect(preview)
        preview()
        lay.addWidget(bb)

    def _insert_token(self, token):
        target = self.folder_pattern if self.folder_pattern.hasFocus() else self.file_pattern
        target.insert(token)
        target.setFocus()

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Data folder", self.root.text())
        if d:
            self.root.setText(d)

    def _browse_media(self):
        folder = QFileDialog.getExistingDirectory(self, "Media folder",
                                                   self.media_root.text() or self.media_root.placeholderText())
        if folder:
            self.media_root.setText(folder)

    def _add_type(self):
        t = self.new_type.text().strip()
        if t and not self.types.findItems(t, 0):
            self.types.addItem(t)
        self.new_type.clear()

    def _accept(self):
        from PySide6.QtWidgets import QMessageBox
        em = self.ws.experiment
        if self.media_root.text() != em.custom_media_root and self.ws.recording.active:
            QMessageBox.warning(self, "Settings", "Finish the active data recording before changing the media folder.")
            return
        folder = self.folder_pattern.text().strip() or em.folder_pattern
        filename = self.file_pattern.text().strip() or em.file_pattern
        errors = validate_patterns(folder, filename)
        if errors:
            QMessageBox.warning(self, "Settings", " ".join(errors))
            return
        try:
            self.exports.save()
            em.set_patterns(folder, filename)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Settings", str(exc))
            return
        em.data_root = Path(self.root.text().strip() or em.data_root)
        em.set_media_root(self.media_root.text())
        types = [self.types.item(i).text() for i in range(self.types.count())]
        em.trial_types = types or em.trial_types
        if self.ws.trial_type not in em.trial_types:
            self.ws.trial_type = em.trial_types[0]
        self.theme_name = self.theme.currentData()
        self.accept()
