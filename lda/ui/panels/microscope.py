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

from PySide6.QtCore import QRect, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QSizePolicy, QToolButton, QVBoxLayout

from ...hardware.cameras.folder_watch import PREVIEW_EXT, FolderWatcher, microscope_stem
from ..theme import icon
from ..widgets.common import Card


class MicroscopePanel(Card):
    notice = Signal(str)

    def __init__(self, ws, theme, settings, parent=None):
        super().__init__("Microscope", parent, margins=(8, 8, 8, 8))
        self.ws = ws
        self.settings = settings
        self.watcher = FolderWatcher()
        self.current: Path | None = None
        self.region = settings.value("camera/nisRegion")
        self.region_size = settings.value("camera/nisWindowSize")
        self.full_frame = None
        self.movie = None
        self.finishing = []             # (movie, context, ended, reason) whose MP4 the encoder is still writing
        self.finish_timer = QTimer(self, interval=250, timeout=self._poll_finishing)
        self.preview = None
        self.preview_timer = QTimer(self, interval=80, timeout=self._preview_frame)
        self.contexts = []
        self.context_times = []
        self.cell_key = None
        controls = QHBoxLayout()
        controls.setSpacing(4)
        self.cell_button = QToolButton()
        self.cell_button.setToolTip("Choose the Cell for data, photos and videos. Keep the same Cell when changing pipettes.")
        self.cell_button.clicked.connect(self.choose_cell)
        controls.addWidget(self.cell_button)
        self.pipette_button = QToolButton(checkable=True)
        self.pipette_button.setToolTip("Include the current pipette number in media filenames")
        self.pipette_button.clicked.connect(self.remember_context)
        controls.addWidget(self.pipette_button)
        controls.addStretch()
        self.body.addLayout(controls)
        naming = QHBoxLayout()
        naming.addWidget(QLabel("Note"))
        self.note = QLineEdit()
        self.note.setPlaceholderText("Optional, e.g. in air")
        self.note.setClearButtonEnabled(True)
        self.note.textChanged.connect(lambda _: self.remember_context())
        naming.addWidget(self.note)
        self.remember_context()
        if sys.platform == "win32":
            self.live = QToolButton(text="NIS Live", checkable=True)
            self.live.setToolTip("Show a live copy of the NIS window. Use Auto and exposure in NIS.")
            self.live.clicked.connect(self.toggle_live)
            controls.addWidget(self.live)
            self.video_button = QToolButton(text="Record")
            self.record_icon = icon("record", theme["rec"])
            self.stop_icon = icon("stop", theme["rec"])
            self.video_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            self.video_button.setIcon(self.record_icon)
            self.video_button.setMinimumWidth(self.video_button.sizeHint().width())
            self.video_button.setToolTip("Record the displayed NIS region to a named MP4")
            self.video_button.setEnabled(False)
            self.video_button.clicked.connect(self.toggle_movie)
            controls.addWidget(self.video_button)
        self.folder_button = self.add_tool(icon("folder", theme["text"]), "Open last saved media folder", self.open_images)
        recent = settings.value("camera/lastMediaFolder", "", type=str)
        self.last_media_folder = Path(recent) if recent else None
        self.folder_button.setEnabled(bool(self.last_media_folder and self.last_media_folder.is_dir()))
        self.device_menu = menu_button = self.add_tool(icon("menu", theme["text"]), "Microscope menu")
        for tool in (self.folder_button, menu_button):
            tool.setIconSize(QSize(16, 16))
            tool.setFixedSize(28, 26)
            tool.setAccessibleName(tool.toolTip())
        menu_button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(menu_button)
        menu.addSection("Photos")
        menu.addAction("Watch NIS save folder…", self.choose_folder)
        self.open_photo_action = menu.addAction("Open last imported photo", self.open_current)
        self.open_photo_action.setEnabled(False)
        if sys.platform == "win32":
            menu.addSection("Live preview")
            self.region_action = menu.addAction("Select microscope image area…", self.choose_region)
            self.region_action.setEnabled(False)
            menu.addAction("Show full NIS window", self.reset_region)
        menu.addSection("Manual import")
        menu.addAction("Import newest from watched folder", self.import_latest)
        menu.addAction("Import image file…", self.import_file)
        menu_button.setMenu(menu)
        self.view = QLabel()
        self.view.setAlignment(Qt.AlignCenter)
        self.view.setMinimumHeight(42)
        self.view.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.view.setStyleSheet(f"background: #293241; border-radius: 4px; color: #e4ebf4;")
        self.view.setWordWrap(True)
        gallery = QHBoxLayout()
        gallery.setSpacing(6)
        gallery.addWidget(self.view, 3)
        sidebar = QVBoxLayout()
        sidebar.setSpacing(2)
        sidebar.addWidget(QLabel("Recent photos", objectName="faint"))
        self.recent_photos = QListWidget()
        self.recent_photos.setAccessibleName("Recent photos")
        self.recent_photos.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.recent_photos.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.recent_photos.setTextElideMode(Qt.ElideMiddle)
        self.recent_photos.itemClicked.connect(self.select_photo)
        self.recent_photos.itemDoubleClicked.connect(lambda item: QDesktopServices.openUrl(
            QUrl.fromLocalFile(item.data(Qt.UserRole))))
        sidebar.addWidget(self.recent_photos, 1)
        gallery.addLayout(sidebar, 1)
        self.body.addLayout(gallery, 1)
        self.body.addLayout(naming)
        self.status = QLabel("Idle", objectName="muted")
        self.header.layout().insertWidget(2, self.status, 1)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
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
            self.note.blockSignals(True)
            self.note.clear()
            self.note.blockSignals(False)
            self.pipette_button.setChecked(False)
        self.cell_button.setText(f"Cell{self.cell}")
        self.pipette_button.setText(f"Pipette {exp.pipette}")
        self.ws.cell = f"Cell{self.cell}"
        stem = microscope_stem(self.cell, str(exp.metadata["lipid"].get("type") or ""),
                               exp.pipette if self.pipette_button.isChecked() else None, self.note.text())
        self.note.setToolTip(f"Media filename: {stem}")
        context = (exp.folder(), exp.experiment_id, exp.pipette, self.cell, stem, exp.media_index())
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
            previous = self.cell
            self.cell = number
            self.note.clear()
            self.settings.setValue(self.cell_setting + "/number", number)
            self.remember_context()
            self.ws.add_event("Cell changed", f"Cell{previous} → Cell{number}", internal=True,
                              extra_info={"cell": f"Cell{number}"})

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
            self._preview_failed(exc)
            return
        self.recent_photos.clearSelection()
        self.waiting_since = time.monotonic()
        self.view.setText("Waiting for the NIS live image…")
        self._set_status("Starting…")
        self.preview_timer.start()
        try:        # start the separate encoder process now, so Record is ready when needed
            from ...hardware.cameras.movie_worker import shared_worker
            shared_worker().ensure()
        except Exception as exc:
            self.notice.emit(f"Video encoder unavailable: {exc}")

    def toggle_movie(self):
        if self.movie is not None:
            self.finish_movie()
            return
        if self.full_frame is None:
            return
        self.remember_context()
        context = self.contexts[-1]
        directory = self.media_folder(context)
        suggested = context[4]
        number = 1
        while (directory / (suggested + ".mp4")).exists():
            number += 1
            suggested = f"{context[4]}_{number}"
        name, accepted = QInputDialog.getText(self, "Record microscope video", f"File name in {directory}",
                                               text=suggested)
        if not accepted or self.full_frame is None:
            return
        try:
            from ...hardware.cameras.preview_movie import PreviewMovie, movie_path
            self.movie = PreviewMovie(movie_path(directory, name))
            self.movie_context = context
        except ImportError as exc:
            self.notice.emit(f"Video needs PySide6 6.8+ with Qt Multimedia: {exc}")
            return
        except FileExistsError:
            self.notice.emit("That video already exists. Choose another name.")
            return
        except (ValueError, OSError, RuntimeError) as exc:
            self.notice.emit(f"Cannot start video: {exc}")
            return
        self.recent_photos.setEnabled(False)
        self.video_button.setText("Stop")
        self.video_button.setIcon(self.stop_icon)
        self.video_button.setToolTip("Stop recording and save the video")
        self._set_status("Starting video…", self.movie.path.name)

    @property
    def video_elapsed(self):
        """Seconds since the current video started recording, or None when no video is recording."""
        movie = self.movie
        if movie is None:
            return None
        return max(0.0, time.time() - (movie.started or movie.requested))

    def finish_movie(self, reason=""):
        if self.movie is None:
            return
        movie, self.movie = self.movie, None
        self._set_status("Live" if self.preview is not None else "Idle")
        self.recent_photos.setEnabled(True)
        self.video_button.setText("Record")
        self.video_button.setIcon(self.record_icon)
        self.video_button.setToolTip("Record the displayed NIS region to a named MP4")
        movie.stop()                      # returns at once; the encoder process writes the MP4
        self.finishing.append((movie, self.movie_context, time.time(), reason))
        self.finish_timer.start()
        self.notice.emit(f"Saving {movie.path.name}…")

    def _poll_finishing(self):
        still = []
        for movie, context, ended, reason in self.finishing:
            try:
                if movie.poll() is None:
                    still.append((movie, context, ended, reason))
                    continue
                self.ws.media_event("video", movie.path, context[:3], f"Cell{context[3]}", context[5],
                                    movie.started or movie.requested, ended, {"video_file": str(movie.path)})
                self.remember_media_folder(movie.path)
                self.notice.emit(f"Saved {movie.path.name}" + (f" · {reason}" if reason else ""))
            except (OSError, RuntimeError, sqlite3.Error) as exc:
                self.notice.emit(f"Video {movie.path.name}: {exc}")
        self.finishing = still
        if not still:
            self.finish_timer.stop()

    def shutdown(self, timeout: float = 60.0):
        """Stop the preview, wait for videos to be written and close the encoder process."""
        from PySide6.QtWidgets import QApplication
        self.detach_live()
        end = time.monotonic() + timeout
        while self.finishing and time.monotonic() < end:
            self._poll_finishing()
            QApplication.processEvents()
            time.sleep(0.05)
        for movie, *_ in self.finishing:
            self.notice.emit(f"Video {movie.path.name} was not finished; the MP4 may be incomplete.")
        self.finishing = []
        from ...hardware.cameras.movie_worker import shared_worker
        shared_worker().shutdown()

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
                self._set_status("Paused", "Restore the NIS window to resume the preview.")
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
                if self.movie is None:
                    self._set_status("Live")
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
                    self.notice.emit("NIS window resized · select the microscope image area again")
            if self.movie is not None:
                try:
                    self.movie.append(image)
                    if self.movie.state == "recording" and self.status.text() != "Recording":
                        self._set_status("Recording", self.movie.path.name)
                except (OSError, RuntimeError) as exc:
                    self.finish_movie(str(exc))
            self.view.setPixmap(QPixmap.fromImage(image).scaled(
                self.view.size(), Qt.KeepAspectRatio, Qt.FastTransformation))
        except RuntimeError as exc:
            self._preview_failed(exc)

    def _set_status(self, state, detail=""):
        self.status.setText(state)
        self.status.setToolTip(detail)

    def _preview_failed(self, exc):
        self.detach_live()
        self._set_status("Preview error", str(exc))
        self.notice.emit(str(exc))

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
        self._set_status("Idle")
        self._show_text()
        if self.current is not None:
            self.show_image(self.current)

    def _show_text(self):
        if self.preview is not None or self.current is not None:
            return
        if self.watcher.folder:
            self.view.setText("New images saved in the watched folder appear here.")
        else:
            self.view.setText("Choose the NIS save folder on Devices.")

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
            self.remember_context()
            context = self.contexts[-1]
            if watched:
                index = max(0, bisect_right(self.context_times, path.stat().st_mtime) - 1)
                context = self.contexts[index]
                if path.parent.resolve() == self.media_folder(context).resolve():
                    self.watcher.mark_done(path, (path.stat().st_size, path.stat().st_mtime))
                    self.notice.emit("Choose a separate NIS save folder to enable automatic import.")
                    return
            ev = self.ws.import_image(path, updated=watched and self.watcher.is_update(path), context=context[:3],
                                      cell=f"Cell{context[3]}", index=context[5], stem=context[4] or f"Cell{context[3]}")
        except sqlite3.Error as exc:
            self.notice.emit(f"Media index error: {exc}")
            if watched:
                self.watcher.mark_failed(path)
            return
        except OSError as exc:
            if watched:
                n = self.watcher.mark_failed(path)
                self.notice.emit(f"Import of {path.name} failed ({exc}); "
                                 + ("will retry." if n < 5 else "giving up after 5 attempts."))
            else:
                self.notice.emit(f"Import failed: {exc}")
            return
        if watched:
            self.watcher.mark_done(path, tuple(ev["signature"]))
        saved = Path(ev["image_file"])
        self.remember_media_folder(saved)
        selected = self.recent_photos.selectedItems()
        item = QListWidgetItem(saved.name)
        item.setData(Qt.UserRole, str(saved))
        item.setToolTip(str(saved))
        self.recent_photos.insertItem(0, item)
        if self.recent_photos.count() > 20:
            self.recent_photos.takeItem(20)
        if self.preview is not None or not selected:
            self.show_image(saved)

    def import_latest(self):
        p = self.watcher.latest()
        if p is None:
            self.notice.emit("No image in the watched folder." if self.watcher.folder else "Choose a folder first.")
            return
        self._import(p)

    def import_file(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Import image", "", "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.nd2)")
        if fn:
            self._import(Path(fn))

    def select_photo(self, item):
        if self.movie is not None:
            return
        path = Path(item.data(Qt.UserRole))
        if self.preview is not None:
            self.current = path
            self.detach_live()
        else:
            self.show_image(path)

    def show_image(self, path: Path):
        self.open_photo_action.setEnabled(True)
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
        item = self.recent_photos.item(0)
        if item is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(item.data(Qt.UserRole)))

    @staticmethod
    def media_folder(context):
        return context[5].parent / f"Cell{context[3]}" / f"Pipette-{context[2]:02d}"

    def remember_media_folder(self, path: Path):
        self.last_media_folder = path.parent
        self.settings.setValue("camera/lastMediaFolder", str(path.parent))
        self.folder_button.setEnabled(True)

    def open_images(self):
        folder = self.last_media_folder
        if folder and folder.is_dir() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            return
        self.notice.emit("Could not open the last saved media folder.")
