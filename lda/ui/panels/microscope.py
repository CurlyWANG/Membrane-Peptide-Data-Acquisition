"""Direct camera and NIS preview, video recording and watched photo imports."""
from __future__ import annotations

import hashlib
import math
import sqlite3
import sys
import time
from bisect import bisect_right
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median

from PySide6.QtCore import QRect, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QMessageBox, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from ...hardware.cameras.direct_camera.values import nis_gain_candidate
from ...hardware.cameras.folder_watch import PREVIEW_EXT, FolderWatcher, microscope_stem
from ..camera_feed import camera_feed, unavailable
from ..camera_snapshot import save_snapshot
from ..theme import icon
from ..widgets.common import Card


class MicroscopePanel(Card):
    notice = Signal(str)
    enlarge = Signal()
    source_changed = Signal(bool)

    def __init__(self, ws, theme, settings, parent=None):
        super().__init__("Microscope", parent, margins=(8, 8, 8, 8))
        self.ws = ws
        self.settings = settings
        self.watcher = FolderWatcher()
        self.current: Path | None = None
        self.feed = camera_feed()
        self.feed.changed.connect(self._feed_changed)
        self.camera_timer = QTimer(self, interval=30, timeout=self._camera_frame)
        self.direct_active = self.releasing = False
        self.pause_message = None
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
        self.snapshot_button = QToolButton(text="Snapshot")
        self.snapshot_button.setToolTip("Save full 8-bit TIFF (F7)")
        self.snapshot_button.clicked.connect(self.snapshot)
        self.snapshot_button.hide()
        naming.addWidget(self.snapshot_button)
        self.photo_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Snapshot")
        self.photo_job = None
        self.photo_poll = QTimer(self, interval=30, timeout=self._poll_photo)
        self.photo_preview = QTimer(self, singleShot=True, interval=900, timeout=self._resume_live)
        self.remember_context()
        self.live = QToolButton(checkable=True)
        self.live.clicked.connect(self._live_clicked)
        controls.addWidget(self.live)
        self.video_button = QToolButton(text="Record")
        self.record_icon = icon("record", theme["rec"])
        self.stop_icon = icon("stop", theme["rec"])
        self.video_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.video_button.setIcon(self.record_icon)
        self.video_button.setMinimumWidth(self.video_button.sizeHint().width())
        self.video_button.setToolTip("Record the selected image area to a named MP4")
        self.video_button.setEnabled(False)
        self.video_button.clicked.connect(self.toggle_movie)
        controls.addWidget(self.video_button)
        self._camera_controls()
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
        menu.setToolTipsVisible(True)
        menu.addSection("画面来源")
        self.direct_action = menu.addAction("相机直连")
        self.nis_action = menu.addAction("NIS 窗口")
        for action, direct in ((self.direct_action, True), (self.nis_action, False)):
            action.setCheckable(True)
            action.triggered.connect(lambda _, d=direct: self.select_source(d))
        menu.addSection("Live preview")
        self.region_action = menu.addAction("Select microscope image area…", self.choose_region)
        self.region_action.setEnabled(False)
        menu.addAction("Show full image", self.reset_region)
        menu.addSection("Manual import")
        menu.addAction("Import newest from watched folder", self.import_latest)
        menu.addAction("Import image file…", self.import_file)
        menu_button.setMenu(menu)
        self.view = QLabel()
        self.expand = QToolButton(self.view, text="⤢")
        self.expand.setToolTip("Microscope view (F8)")
        self.expand.setFixedSize(28, 26)
        self.expand.clicked.connect(lambda: self.enlarge.emit())
        self.view.installEventFilter(self)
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
        self.header.layout().setStretch(1, 0)
        self.header.layout().insertWidget(2, self.status, 1)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        folder = settings.value("camera/folder")
        if folder and Path(folder).is_dir():
            self.watcher.set_folder(Path(folder))
        self.select_source(settings.value("camera/source") != "nis", persist=False)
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

    def _camera_controls(self):
        self.camera_controls = QWidget()
        row = QHBoxLayout(self.camera_controls)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.exposure = QLineEdit()
        self.gain = QLineEdit()
        self.fps = QLabel("— fps")
        self.auto = QCheckBox("Auto")
        self.auto.hide()
        for title, field, method in (("Exp ms", self.exposure, "set_exposure_ms"),
                                     ("Gain", self.gain, "set_gain")):
            row.addWidget(QLabel(title))
            field.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            field.setMinimumWidth(40)
            field.setAccessibleName(title)
            field.editingFinished.connect(lambda f=field, m=method: self._edit(f, m))
            row.addWidget(field, 1)
            if field is self.exposure:
                row.addWidget(self.fps)
        self.auto.clicked.connect(lambda checked: self._configure("set_auto", checked))
        row.addWidget(self.auto)
        self.camera_controls.setEnabled(False)
        self.body.addWidget(self.camera_controls)

    def _edit(self, field, method):
        if not field.isModified() or not self.camera_controls.isEnabled():
            return
        try:
            if field is self.gain:
                value = int(field.text())
                lo, hi = self.feed.info.get("gain_range", (0, 22))
                if not lo <= value <= hi:
                    raise ValueError
            else:
                value = float(field.text())
            if not math.isfinite(value) or (field is self.exposure and value <= 0):
                raise ValueError
        except ValueError:
            self._readback(self.feed.info)
            return
        field.setModified(False)
        self._configure(method, value)

    def _configure(self, method, value):
        if self.movie is None and self.direct_active:
            self.camera_controls.setEnabled(False)
            self.video_button.setEnabled(False)
            self.feed.configure(method, value)

    def _readback(self, info):
        ms = info.get("exposure_ms")
        # Single DS-Qi1Mc observation on 2026-12-14: 25 ms exposure, ~84 ms period.
        self.period_ms = ms + 60 if ms is not None else None
        self.intervals = deque(maxlen=9)
        self.exposure.setText(f"{ms:g}" if ms is not None else info.get("exposure_display") or "—")
        self.exposure.setToolTip(info.get("exposure_display") or self.exposure.text())
        self.fps.setText(f"≈{1000/self.period_ms:.1f} fps" if self.period_ms else "— fps")
        step = info.get("gain")
        text = f"档位 {step}" if step is not None else "不支持"
        if "gain_multiplier" in info:
            text = f"{info['gain_multiplier']:g}×（{text}）"
        elif (candidate := nis_gain_candidate(info)) is not None:
            text = f"≈{candidate:g}×（NIS 档位表，待核实）· {text}"
        self.gain.setText(text)
        self.gain.setCursorPosition(0)
        self.gain.setToolTip(f"{text} · 输入整数档位")
        self.gain.setEnabled(info.get("gain") is not None)
        self.auto.setVisible(info.get("auto_available", False))
        self.auto.setChecked(info.get("auto", False))
        self.camera_controls.setEnabled(self.movie is None)
        self.period_anchor = None
        self.video_button.setEnabled(self.movie is not None or
                                     (self.full_frame is not None and bool(self.period_ms)))

    def select_source(self, direct, *, persist=True):
        if persist:
            if direct != self.direct:
                self.detach_live()
            self.settings.setValue("camera/source", "camera-direct" if direct else "nis")
        self.direct = direct
        self.expand.setVisible(direct)
        self.source_changed.emit(direct)
        self.direct_action.setChecked(direct)
        self.nis_action.setChecked(not direct)
        reason = unavailable(self.ws.simulated)
        self.direct_action.setEnabled(not reason)
        self.direct_action.setToolTip(reason or "Camera Live")
        self.direct_action.setStatusTip(reason)
        self.nis_action.setEnabled(sys.platform == "win32" or self.ws.simulated)
        self.live.setText("Camera Live" if direct else "NIS Live")
        self.live.setEnabled(not reason if direct else self.nis_action.isEnabled())
        self.live.setToolTip(reason if direct else "Show a live copy of the NIS window.")
        self.camera_controls.setVisible(direct)
        self.region_key, self.size_key = (("camera/directRegion", "camera/directSize") if direct
                                          else ("camera/nisRegion", "camera/nisWindowSize"))
        self.region = self.settings.value(self.region_key)
        self.region_size = self.settings.value(self.size_key)
        self._show_text()

    def _live_clicked(self, checked):
        if not checked:
            self.detach_live()
        elif self.direct:
            self._connect_camera()
        else:
            self.toggle_live(True)

    def _connect_camera(self, approved=frozenset()):
        if not self.feed.start(self.ws.simulated, approved):
            self.live.setChecked(False)
            self.notice.emit("请等待相机释放")
            return
        self.direct_active = True
        self.live.setChecked(True)
        self.recent_photos.clearSelection()
        self.frame_number = None
        self.view.setText(self.pause_message if self.pause_message is not None else "Connecting…")
        self._set_status("Starting…")

    def _feed_changed(self, state, data):
        if state == "released" and self.releasing:
            self.notice.emit("相机已释放，可以打开 NIS")
        if not self.direct_active:
            if state == "error" and self.releasing:
                self.notice.emit(data)
            self.releasing = False
            return
        if state == "live":
            self._readback(data)
            self.camera_timer.start()
            self.snapshot_button.show()
            return
        self.detach_live()
        if state == "nis":
            box = QMessageBox(QMessageBox.Warning, "Camera Live", data, QMessageBox.Cancel, self)
            switch = box.addButton("改用 NIS 窗口", QMessageBox.AcceptRole)
            box.exec()
            if box.clickedButton() == switch:
                self.select_source(False)
        elif state == "confirm":
            if QMessageBox.question(self, "Camera Live",
                    f"检测到已有 DsU2.exe（PID {sorted(data)}）。结束它并连接相机？",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                self._connect_camera(data)
        elif state == "error":
            self.view.setText(self.pause_message or data)
            self.notice.emit(data)

    def pause_drawing(self, message=None):
        """Keep feeding the recorder while another view owns the display."""
        self.pause_message = message
        if message is not None:
            self.view.setText(message)
        elif self.full_frame is not None:
            self._draw(self._crop(self.full_frame))
        elif self.direct_active:
            self.view.setText("Connecting…")
        elif self.current is not None:
            self.show_image(self.current)
        else:
            self._show_text()

    def _camera_frame(self):
        frame = self.feed.latest_frame()
        if frame is None or frame.number < 0:
            return
        age = max(0, (time.monotonic_ns() - frame.arrival_ns) // 1_000_000)
        self._set_status(f"{'Recording' if self.movie else 'Live'} · {age} ms", f"Frame {frame.number}")
        if self.frame_number == frame.number:
            return
        self.frame_number = frame.number
        if self.period_anchor is not None:
            number, arrival = self.period_anchor
            if frame.number > number and frame.arrival_ns > arrival:
                # Normalize skipped frame numbers before taking the rolling median.
                self.intervals.append((frame.arrival_ns - arrival) / (frame.number - number) / 1e6)
                if len(self.intervals) >= 3 or self.period_ms is None:
                    self.period_ms = median(self.intervals)
                    self.fps.setText(f"≈{1000/self.period_ms:.1f} fps")
        self.period_anchor = frame.number, frame.arrival_ns
        self.sharpness = getattr(frame, "sharpness", 0.)
        self.arrival_ns = frame.arrival_ns
        self.full_frame = QImage(frame.pixels.data, frame.width, frame.height,
                                 frame.width, QImage.Format_Grayscale8).copy()
        self.video_button.setEnabled(self.movie is not None or
                                     (self.camera_controls.isEnabled() and bool(self.period_ms)))
        self.region_action.setEnabled(self.movie is None)
        image = self._crop(self.full_frame)
        if self.movie:
            try:
                if self.first_number is None:
                    self.first_number = frame.number
                self.movie.append(image, round((frame.number - self.first_number) * self.movie_period_ms * 1000))
                if not self.movie.count:
                    self.first_number = None
            except (RuntimeError, OSError) as exc:
                self.finish_movie(str(exc))
        if not self.photo_preview.isActive():
            self._draw(image)

    def snapshot(self):
        """Shared action for F7 and any view of this live session."""
        if not self.direct_active or self.feed.state != "live" or self.photo_job is not None:
            return
        frame = self.feed.latest_frame()
        if frame is None or frame.number < 0:
            self.notice.emit("Snapshot unavailable: waiting for a camera frame.")
            return
        stamp = time.time() - (time.monotonic_ns() - frame.arrival_ns) / 1e9
        self.remember_context()
        context = self.contexts[-1]
        # Ring.latest already copied the pixels. Keep that immutable frame alive.
        self.photo_job = self.photo_writer.submit(save_snapshot, self.ws, frame, dict(self.feed.info),
                                                  context, self.media_folder(context), stamp)
        self.photo_frame = frame
        self.snapshot_button.setEnabled(False)
        self.photo_poll.start()

    def _poll_photo(self):
        if self.photo_job is None or not self.photo_job.done():
            return
        self.photo_poll.stop()
        job, self.photo_job = self.photo_job, None
        frame, self.photo_frame = self.photo_frame, None
        self.snapshot_button.setEnabled(True)
        try:
            event = job.result()
        except Exception as exc:
            self.notice.emit(f"Snapshot failed: {exc}")
            return
        self.ws.bus.publish("event.added", event)
        self._add_photo(Path(event["image_file"]))
        if self.direct_active and frame is not None and self.pause_message is None:
            self._draw(QImage(frame.pixels.data, frame.width, frame.height,
                              frame.width, QImage.Format_Grayscale8))
            self.photo_preview.start()

    def _resume_live(self):
        if self.direct_active and self.full_frame is not None:
            self._draw(self._crop(self.full_frame))

    def _crop(self, image):
        if isinstance(self.region, QRect) and isinstance(self.region_size, QSize):
            if image.size() == self.region_size:
                return image.copy(self.region)
            self.reset_region()
            self.notice.emit("Image resized · select the microscope image area again")
        return image

    def _draw(self, image):
        if self.pause_message is None:
            self.view.setPixmap(QPixmap.fromImage(image).scaled(
                self.view.size(), Qt.KeepAspectRatio, Qt.FastTransformation))

    def toggle_live(self, checked):
        """Original NIS preview entry point."""
        if not checked:
            self.detach_live()
            return
        if self.direct_active or self.preview is not None:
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

    def toggle_movie(self, *, dialog_parent=None):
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
        name, accepted = QInputDialog.getText(dialog_parent or self, "Record microscope video",
                                               f"File name in {directory}", text=suggested)
        if not accepted or self.full_frame is None:
            return
        try:
            from ...hardware.cameras.preview_movie import PreviewMovie, movie_path
            path = movie_path(directory, name)
            if self.direct_active:
                if not self.camera_controls.isEnabled() or not self.period_ms:
                    return
                # Use input timestamps. A fixed encoder rate drops or duplicates frames across gaps.
                self.movie_period_ms = self.period_ms
                self.movie = PreviewMovie(path, fps=0)
                self.first_number = None
                info = self.feed.info
                self.movie.metadata = dict(source="camera-direct", exposure_ms=info["exposure_ms"],
                                           exposure_display=info.get("exposure_display"), gain=info["gain"],
                                           gain_step=info["gain"], gain_display=info.get("gain_display"),
                                           contrast=info.get("contrast"))
                if "gain_multiplier" in info:
                    self.movie.metadata["gain_multiplier"] = info["gain_multiplier"]
                self.camera_controls.setEnabled(False)
            else:
                self.movie = PreviewMovie(path)
            self.movie_context = context
            if self.direct_active:
                try:
                    self.ws.add_event("Video started", path.name, extra_info=self.movie.metadata.copy())
                except (OSError, RuntimeError) as exc:
                    self.finish_movie("Event log unavailable")
                    self.notice.emit(f"Cannot log video start: {exc}")
                    return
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
        self._set_status("Live" if self.direct_active or self.preview is not None else "Idle")
        self.camera_controls.setEnabled(self.direct_active)
        self.recent_photos.setEnabled(True)
        self.video_button.setText("Record")
        self.video_button.setIcon(self.record_icon)
        self.video_button.setToolTip("Record the selected image area to a named MP4")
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
                extra = {"video_file": str(movie.path), **movie.metadata}
                self.ws.media_event("video", movie.path, context[:3], f"Cell{context[3]}", context[5],
                                    movie.started or movie.requested, ended, extra)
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
        self.live.setEnabled(False)
        if not self.feed.shutdown(min(timeout, 4)):
            self.notice.emit("相机释放超时，已请求强制退出")
        end = time.monotonic() + timeout
        while (self.finishing or self.photo_job is not None) and time.monotonic() < end:
            self._poll_finishing()
            QApplication.processEvents()
            time.sleep(0.05)
        self.photo_writer.shutdown(wait=False)
        if self.photo_job is not None:
            self.notice.emit("Snapshot still saving at shutdown.")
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
            self.settings.setValue(self.region_key, rect)
            self.settings.setValue(self.size_key, frame.size())

    def reset_region(self):
        if self.movie is not None:
            self.finish_movie("Region changed")
        self.region = self.region_size = None
        self.settings.remove(self.region_key)
        self.settings.remove(self.size_key)

    def _preview_frame(self):
        if self.preview is None:
            return
        try:
            if self.preview.minimized_and_stalled():
                self.finish_movie("Preview paused")
                self.video_button.setEnabled(False)
                self.view.setText("NIS is minimized. Restore it to resume the preview.")
                self._set_status("Paused", "Restore the NIS window to resume the preview.")
                self.waiting_since = time.monotonic()
                self.full_frame = None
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
            self.region_action.setEnabled(self.movie is None)
            self.video_button.setEnabled(True)
            image = self._crop(image)
            if self.movie is not None:
                try:
                    self.movie.append(image)
                    if self.movie.state == "recording" and self.status.text() != "Recording":
                        self._set_status("Recording", self.movie.path.name)
                except (OSError, RuntimeError) as exc:
                    self.finish_movie(str(exc))
            self._draw(image)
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
        self.video_button.setEnabled(False)
        self.preview_timer.stop()
        if self.direct_active:
            self.snapshot_button.hide()
            self.photo_preview.stop()
            self.photo_frame = None
            self.direct_active = False
            self.releasing = self.feed.state != "idle"
            self.camera_timer.stop()
            self.camera_controls.setEnabled(False)
            self.exposure.clear()
            self.gain.clear()
            self.fps.setText("— fps")
            self.auto.hide()
            self.feed.release()
        self.full_frame = None
        self.region_action.setEnabled(False)
        preview, self.preview = self.preview, None
        if preview is not None:
            preview.stop()
            preview.deleteLater()
        self.live.setChecked(False)
        self.view.clear()
        self._set_status("Idle")
        if self.pause_message is not None:
            self.view.setText(self.pause_message)
            return
        self._show_text()
        if self.current is not None:
            self.show_image(self.current)

    def _show_text(self):
        if self.pause_message is not None or self.direct_active or self.preview is not None or self.current is not None:
            return
        if self.direct:
            self.view.setText("Press Camera Live to connect." if self.live.isEnabled() else self.live.toolTip())
        elif self.watcher.folder:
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
        self._add_photo(Path(ev["image_file"]))

    def _add_photo(self, saved):
        self.remember_media_folder(saved)
        selected = self.recent_photos.selectedItems()
        item = QListWidgetItem(saved.name)
        item.setData(Qt.UserRole, str(saved))
        item.setToolTip(str(saved))
        self.recent_photos.insertItem(0, item)
        if self.recent_photos.count() > 20:
            self.recent_photos.takeItem(20)
        if self.direct_active or self.preview is not None or not selected:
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
        if self.direct_active or self.preview is not None:
            self.current = path
            self.detach_live()
        else:
            self.show_image(path)

    def show_image(self, path: Path):
        self.open_photo_action.setEnabled(True)
        self.current = path
        if self.direct_active or self.preview is not None:
            return
        self._pix = None
        if self.pause_message is not None:
            return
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
        if (self.pause_message is None and not self.direct_active and self.preview is None
                and getattr(self, "_pix", None) is not None and self.current is not None):
            self.view.setPixmap(self._pix.scaled(self.view.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def eventFilter(self, obj, event):
        if obj is self.view:
            if event.type() == event.Type.Resize:
                self.expand.move(max(0, obj.width() - 32), 4)
            elif event.type() == event.Type.MouseButtonDblClick and self.direct and event.button() == Qt.LeftButton:
                self.enlarge.emit()
                return True
        return super().eventFilter(obj, event)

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
