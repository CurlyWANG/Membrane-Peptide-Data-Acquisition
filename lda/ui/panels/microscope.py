"""Microscope card: shows images saved by NIS-Elements (or any program) into a watched folder.

No native camera control in V1.0. New, completely written image files are copied into the
current pipette's images folder and logged as "Image captured" events (with the file's
modification time, which is not the exposure time).
"""
from __future__ import annotations

import sys
import time
from bisect import bisect_right
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QFileDialog, QLabel, QMenu, QSizePolicy, QToolButton

from ...hardware.cameras.folder_watch import PREVIEW_EXT, FolderWatcher
from ..theme import icon
from ..widgets.common import Card


class MicroscopePanel(Card):
    def __init__(self, ws, theme, settings, parent=None):
        super().__init__("Microscope", parent, margins=(8, 8, 8, 8))
        self.ws = ws
        self.settings = settings
        self.watcher = FolderWatcher()
        self.current: Path | None = None
        self.preview = None
        self.preview_timer = QTimer(self, interval=80, timeout=self._preview_frame)
        self.contexts = []
        self.context_times = []
        self.remember_context()
        if sys.platform == "win32":
            self.live = QToolButton(text="NIS Live", checkable=True)
            self.live.setToolTip("Show a live copy of the NIS window. Use Auto and exposure in NIS.")
            self.live.clicked.connect(self.toggle_live)
            self.add_header_widget(self.live)
        b = self.add_tool(icon("folder", theme["text"]), "Image folder")
        b.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(b)
        m.addAction("Watch NIS-Elements save folder…", self.choose_folder)
        m.addAction("Import image file…", self.import_file)
        m.addAction("Open this pipette's images folder", self.open_images)
        b.setMenu(m)
        self.add_tool(icon("camera", theme["text"]), "Import the newest image in the watched folder now",
                      self.import_latest)
        self.add_tool(icon("popout", theme["text"]), "Open the shown image", self.open_current)
        self.view = QLabel()
        self.view.setAlignment(Qt.AlignCenter)
        self.view.setMinimumHeight(150)
        self.view.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.view.setStyleSheet(f"background: {theme['surface_alt']}; border-radius: 4px; color: {theme['muted']};")
        self.view.setWordWrap(True)
        self.body.addWidget(self.view, 1)
        self.status = QLabel("", objectName="faint")
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)
        folder = settings.value("camera/folder")
        if folder and Path(folder).is_dir():
            self.watcher.set_folder(Path(folder))
        self._show_text()
        self.timer = QTimer(self, interval=1000, timeout=self._poll)
        self.timer.start()

    def remember_context(self):
        exp = self.ws.experiment
        context = (exp.folder(), exp.experiment_id, exp.pipette)
        if not self.contexts or self.contexts[-1] != context:
            self.context_times.append(time.time())
            self.contexts.append(context)

    def toggle_live(self, checked):
        if not checked:
            self.detach_live()
            return
        if self.preview is not None:
            return
        try:
            from ...hardware.cameras.nis_window import NisPreview
            self.preview = NisPreview(self)
            self.preview.start()
        except (ImportError, OSError, RuntimeError) as exc:
            self.detach_live()
            self.status.setText(str(exc))
            return
        self.waiting_since = time.monotonic()
        self.view.setText("Waiting for the NIS live image…")
        self.status.setText("Starting NIS preview")
        self.preview_timer.start()

    def _preview_frame(self):
        if self.preview is None:
            return
        try:
            image = self.preview.frame()
            if image.isNull():
                if self.waiting_since is None:
                    self.waiting_since = time.monotonic()
                if time.monotonic() - self.waiting_since > 5:
                    raise RuntimeError("No NIS frames. Restore the NIS window, select Live, then reconnect.")
                return
            if self.waiting_since is not None:
                self.status.setText("NIS preview · exposure and Auto capture in NIS")
                self.waiting_since = None
            self.view.setPixmap(QPixmap.fromImage(image).scaled(
                self.view.size(), Qt.KeepAspectRatio, Qt.FastTransformation))
        except RuntimeError as exc:
            self.detach_live()
            self.status.setText(str(exc))

    def detach_live(self):
        self.preview_timer.stop()
        preview, self.preview = self.preview, None
        if preview is not None:
            preview.stop()
            preview.deleteLater()
        if hasattr(self, "live"):
            self.live.setChecked(False)
        self.view.clear()
        self._show_text()
        if self.current is not None:
            self.show_image(self.current)

    def _show_text(self):
        if self.watcher.folder:
            self.status.setText(f"Watching {self.watcher.folder.name}")
            if self.current is None:
                self.view.setText("New images saved in the watched folder appear here.")
        else:
            self.status.setText("")
            self.view.setText("Choose the folder where NIS-Elements saves images\n(folder button above).")

    def choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Folder where the camera software saves images",
                                             str(self.watcher.folder or Path.home()))
        if d:
            self.watcher.set_folder(Path(d))
            self.settings.setValue("camera/folder", d)
            self._show_text()

    def _poll(self):
        self.remember_context()
        for p in self.watcher.poll():
            self._import(p, watched=True)

    def _import(self, path: Path, watched: bool = False):
        try:
            context = None
            if watched:
                index = max(0, bisect_right(self.context_times, path.stat().st_mtime) - 1)
                context = self.contexts[index]
                if path.parent.resolve() == (context[0] / "images").resolve():
                    self.watcher.mark_done(path, (path.stat().st_size, path.stat().st_mtime))
                    self.status.setText("Choose a separate NIS save folder to enable automatic import.")
                    return
            ev = self.ws.import_image(path, updated=watched and self.watcher.is_update(path), context=context)
        except OSError as exc:
            if watched:
                n = self.watcher.mark_failed(path)
                self.status.setText(f"Import of {path.name} failed ({exc}); "
                                    + ("will retry." if n < 5 else "giving up after 5 attempts."))
            else:
                self.status.setText(f"Import failed: {exc}")
            return
        if watched:
            self.watcher.mark_done(path, tuple(ev["signature"]))
        self.show_image(Path(ev["image_file"]))
        self.status.setText(f"Imported {Path(ev['image_file']).name}")

    def import_latest(self):
        p = self.watcher.latest()
        if p is None:
            self.status.setText("No image in the watched folder." if self.watcher.folder else "Choose a folder first.")
            return
        self._import(p)

    def import_file(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Import image", "", "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.nd2)")
        if fn:
            self._import(Path(fn))

    def show_image(self, path: Path):
        self.current = path
        if self.preview is not None:
            return
        self._pix = None
        if path.suffix.lower() not in PREVIEW_EXT:
            self.view.setText(f"{path.name}\n(no preview for this format)")
            return
        pm = QPixmap(str(path))
        if pm.isNull():
            self.view.setText(f"{path.name}\n(cannot be previewed)")
            return
        self._pix = pm
        self._fit()

    def _fit(self):
        if self.preview is None and getattr(self, "_pix", None) is not None and self.current is not None:
            self.view.setPixmap(self._pix.scaled(self.view.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def open_current(self):
        if self.current:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.current)))

    def open_images(self):
        d = self.ws.experiment.folder() / "images"
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))
