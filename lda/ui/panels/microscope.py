"""Microscope card: shows images saved by NIS-Elements (or any program) into a watched folder.

No native camera control in V1.0. New, completely written image files are copied into the
current pipette's images folder and logged as "Image captured" events (with the file's
modification time, which is not the exposure time).
"""
from __future__ import annotations

import hashlib
import sqlite3
import sys
import time
from bisect import bisect_right
from pathlib import Path

from PySide6.QtCore import QProcess, QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QFileDialog, QInputDialog, QLabel, QMenu, QSizePolicy, QToolButton

from ...hardware.cameras.folder_watch import IMPORT_EXT, PREVIEW_EXT, FolderWatcher, photo_stem
from ..theme import icon
from ..widgets.common import Card


class MicroscopePanel(Card):
    def __init__(self, ws, theme, settings, parent=None):
        super().__init__("Microscope", parent, margins=(8, 8, 8, 8))
        self.ws = ws
        self.settings = settings
        self.watcher = FolderWatcher()
        self.current: Path | None = None
        self.region = settings.value("camera/nisRegion")
        self.region_size = settings.value("camera/nisWindowSize")
        self.full_frame = None
        self.pending_photo = None
        self.movie = None
        self.preview = None
        self.preview_timer = QTimer(self, interval=80, timeout=self._preview_frame)
        self.contexts = []
        self.context_times = []
        self.cell_key = None
        self.cell_button = QToolButton()
        self.cell_button.setToolTip("Choose the Cell for data, photos and videos. Keep the same Cell when changing pipettes.")
        self.cell_button.clicked.connect(self.choose_cell)
        self.add_header_widget(self.cell_button)
        self.remember_context()
        if sys.platform == "win32":
            self.live = QToolButton(text="NIS Live", checkable=True)
            self.live.setToolTip("Show a live copy of the NIS window. Use Auto and exposure in NIS.")
            self.live.clicked.connect(self.toggle_live)
            self.add_header_widget(self.live)
            self.photo_button = QToolButton(text="Photo")
            self.photo_button.setToolTip("Trigger Auto in NIS and archive the original photo")
            self.auto_process = QProcess(self)
            self.auto_process.finished.connect(self._auto_finished)
            self.auto_process.errorOccurred.connect(self._auto_error)
            self.photo_button.clicked.connect(self.take_photo)
            self.add_header_widget(self.photo_button)
            self.video_button = QToolButton(text="Record")
            self.video_button.setToolTip("Record the displayed NIS region to a named MP4")
            self.video_button.setEnabled(False)
            self.video_button.clicked.connect(self.toggle_movie)
            self._hl.addWidget(self.video_button)
        b = self.add_tool(icon("folder", theme["text"]), "Image folder")
        b.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(b)
        if sys.platform == "win32":
            self.region_action = m.addAction("Select microscope image area…", self.choose_region)
            self.region_action.setEnabled(False)
            m.addAction("Show full NIS window", self.reset_region)
        m.addAction("Photo file name…", self.choose_photo_name)
        m.addAction("Watch NIS-Elements save folder…", self.choose_folder)
        m.addAction("Import image file…", self.import_file)
        m.addAction("Open current Cell and pipette media folder", self.open_images)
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
        key = (str(exp.data_root), exp.experiment_id)
        if key != self.cell_key:
            self.cell_key = key
            scope = hashlib.sha256(repr(key).encode()).hexdigest()
            self.cell_setting = f"camera/cells/{scope}"
            self.cell = self.settings.value(self.cell_setting + "/number", 1, type=int)
            self.photo_name = self.settings.value(self.cell_setting + "/name", "", type=str)
        self.cell_button.setText(f"Cell{self.cell}")
        self.ws.cell = f"Cell{self.cell}"
        context = (exp.folder(), exp.experiment_id, exp.pipette, self.cell, self.photo_name, exp.media_index())
        if not self.contexts or self.contexts[-1] != context:
            if self.contexts and self.contexts[-1][:4] != context[:4]:
                self.finish_movie("Cell or pipette changed")
                if self.contexts[-1][:3] == context[:3] and self.ws.recording.active:
                    self.ws.recording.add_marker(self.ws.acquisition.next_index, "cell", self.ws.cell)
            self.context_times.append(time.time())
            self.contexts.append(context)

    def choose_cell(self):
        number, ok = QInputDialog.getInt(self, "Select Cell", "Cell number", self.cell, 1, 999999)
        if ok and number != self.cell:
            self.cell = number
            self.photo_name = ""
            self.settings.setValue(self.cell_setting + "/number", number)
            self.settings.setValue(self.cell_setting + "/name", "")
            self.remember_context()

    def choose_photo_name(self):
        name, ok = QInputDialog.getText(self, "Photo file name",
                                        f"Base name for Cell{self.cell} photos (blank uses Cell{self.cell})",
                                        text=self.photo_name)
        if ok:
            try:
                self.photo_name = photo_stem(name) if name.strip() else ""
            except ValueError as exc:
                self.status.setText(str(exc))
                return
            self.settings.setValue(self.cell_setting + "/name", self.photo_name)
            self.remember_context()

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

    def take_photo(self):
        from ...hardware.cameras.nis_auto import AUTO_COMMAND

        if self.pending_photo or self.auto_process.state() != QProcess.NotRunning:
            return
        if not self.watcher.folder or not self.watcher.folder.is_dir():
            self.choose_folder()
        folder = self.watcher.folder
        if not folder or not folder.is_dir():
            self.status.setText("Select the NIS Auto Capture folder first.")
            return
        self.remember_context()
        context = self.contexts[-1]
        if folder.resolve() == self.media_folder(context).resolve():
            self.status.setText("Choose a NIS save folder separate from the media archive.")
            return
        try:
            before = {}
            for path in folder.iterdir():
                if path.suffix.lower() in IMPORT_EXT:
                    stat = path.stat()
                    before[path] = (stat.st_size, stat.st_mtime_ns)
        except OSError as exc:
            self.status.setText(f"Cannot read the NIS save folder: {exc}")
            return
        self.pending_photo = (folder, before, context, time.monotonic())
        self.photo_button.setEnabled(False)
        self.status.setText("Requesting Auto capture in NIS…")
        self.auto_process.start("powershell.exe", ["-NoProfile", "-NonInteractive", "-STA", "-Command", AUTO_COMMAND])

    def _auto_finished(self, code, _status):
        if self.pending_photo:
            if code:
                error = bytes(self.auto_process.readAllStandardError()).decode(errors="replace").strip()
                self._end_photo(error or "NIS Auto could not be invoked.")
            else:
                self.status.setText("Waiting for the original photo from NIS…")
        self.photo_button.setEnabled(self.pending_photo is None)

    def _auto_error(self, _error):
        if self.pending_photo:
            self._end_photo(self.auto_process.errorString())

    def _end_photo(self, message):
        self.pending_photo = None
        self.photo_button.setEnabled(self.auto_process.state() == QProcess.NotRunning)
        self.status.setText(message)

    def toggle_movie(self):
        if self.movie is not None:
            self.finish_movie()
            return
        if self.full_frame is None:
            return
        self.remember_context()
        context = self.contexts[-1]
        directory = self.media_folder(context)
        name, accepted = QInputDialog.getText(self, "Record microscope video", f"File name in {directory}",
                                               text=time.strftime(f"Cell{context[3]}_Pipette-{context[2]:02d}_%Y%m%d-%H%M%S"))
        if not accepted or self.full_frame is None:
            return
        try:
            from ...hardware.cameras.preview_movie import PreviewMovie, movie_path
            self.movie = PreviewMovie(movie_path(directory, name))
            self.movie_context = context
            self.movie_started = time.time()
        except ImportError as exc:
            self.status.setText(f"Video needs PySide6 6.8+ with Qt Multimedia: {exc}")
            return
        except FileExistsError:
            self.status.setText("That video already exists. Choose another name.")
            return
        except (ValueError, OSError, RuntimeError) as exc:
            self.status.setText(f"Cannot start video: {exc}")
            return
        self.video_button.setText("Stop")
        self.status.setText(f"Recording {self.movie.path.name}")

    def finish_movie(self, reason=""):
        if self.movie is None:
            return
        movie, self.movie = self.movie, None
        self.video_button.setText("Record")
        try:
            movie.stop()
            context = self.movie_context
            self.ws.media_event("video", movie.path, context[:3], f"Cell{context[3]}", context[5],
                                self.movie_started, time.time(), {"video_file": str(movie.path)})
            self.status.setText(f"Saved {movie.path.name}" + (f" · {reason}" if reason else ""))
        except (OSError, RuntimeError, sqlite3.Error) as exc:
            self.status.setText(f"Video {movie.path.name}: {exc}")

    def choose_region(self):
        if self.movie is not None or self.full_frame is None:
            return
        from ..dialogs.nis_region import select_region
        frame = self.full_frame
        rect = select_region(frame, self)
        if rect is not None:
            self.region, self.region_size = rect, frame.size()
            self.settings.setValue("camera/nisRegion", rect)
            self.settings.setValue("camera/nisWindowSize", frame.size())

    def reset_region(self):
        if self.movie is not None:
            self.finish_movie("Region changed")
        self.region = self.region_size = None
        self.settings.remove("camera/nisRegion")
        self.settings.remove("camera/nisWindowSize")

    def _preview_frame(self):
        if self.preview is None:
            return
        try:
            if self.preview.minimized_and_stalled():
                self.finish_movie("Preview paused")
                if hasattr(self, "video_button"):
                    self.video_button.setEnabled(False)
                self.view.setText("NIS is minimized. Restore it to resume the preview.")
                self.status.setText("NIS preview paused")
                self.waiting_since = time.monotonic()
                self.full_frame = None
                if hasattr(self, "region_action"):
                    self.region_action.setEnabled(False)
                return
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
            self.full_frame = image
            if hasattr(self, "region_action"):
                self.region_action.setEnabled(self.movie is None)
                self.video_button.setEnabled(True)
            if isinstance(self.region, QRect) and isinstance(self.region_size, QSize):
                if image.size() == self.region_size:
                    image = image.copy(self.region)
                else:
                    self.reset_region()
                    self.status.setText("NIS window resized · select the microscope image area again")
            if self.movie is not None:
                try:
                    self.movie.append(image)
                except (OSError, RuntimeError) as exc:
                    self.finish_movie(str(exc))
            self.view.setPixmap(QPixmap.fromImage(image).scaled(
                self.view.size(), Qt.KeepAspectRatio, Qt.FastTransformation))
        except RuntimeError as exc:
            self.detach_live()
            self.status.setText(str(exc))

    def detach_live(self):
        self.finish_movie("Preview stopped")
        if hasattr(self, "video_button"):
            self.video_button.setEnabled(False)
        self.preview_timer.stop()
        self.full_frame = None
        if hasattr(self, "region_action"):
            self.region_action.setEnabled(False)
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
            context = None
            if self.pending_photo:
                folder, before, requested_context, _ = self.pending_photo
                try:
                    st = p.stat()
                except OSError:
                    continue
                if p.parent == folder and before.get(p) != (st.st_size, st.st_mtime_ns):
                    context = requested_context
            if self._import(p, watched=True, context=context) and context is not None:
                self._end_photo(self.status.text())
        if self.pending_photo and time.monotonic() - self.pending_photo[3] > 45:
            if self.auto_process.state() != QProcess.NotRunning:
                self.auto_process.kill()
            self._end_photo("No photo confirmed. Check the Auto Capture folder in NIS before retrying.")

    def _import(self, path: Path, watched: bool = False, context=None):
        try:
            self.remember_context()
            if context is None and watched:
                index = max(0, bisect_right(self.context_times, path.stat().st_mtime) - 1)
                context = self.contexts[index]
            context = context or self.contexts[-1]
            if watched:
                if path.parent.resolve() == self.media_folder(context).resolve():
                    self.watcher.mark_done(path, (path.stat().st_size, path.stat().st_mtime))
                    self.status.setText("Choose a separate NIS save folder to enable automatic import.")
                    return
            ev = self.ws.import_image(path, updated=watched and self.watcher.is_update(path), context=context[:3],
                                      cell=f"Cell{context[3]}", index=context[5], stem=context[4] or f"Cell{context[3]}")
        except sqlite3.Error as exc:
            self.status.setText(f"Media index error: {exc}")
            if watched:
                self.watcher.mark_failed(path)
            return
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
        return True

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

    @staticmethod
    def media_folder(context):
        return context[5].parent / f"Cell{context[3]}" / f"Pipette-{context[2]:02d}"

    def open_images(self):
        self.remember_context()
        d = self.media_folder(self.contexts[-1])
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))
