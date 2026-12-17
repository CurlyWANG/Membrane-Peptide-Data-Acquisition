"""Direct camera and NIS preview, video recording and watched photo imports."""
from __future__ import annotations

import hashlib
import sqlite3
import sys
import time
from bisect import bisect_right
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median

from shiboken6 import isValid
from PySide6.QtCore import QRect, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (
    QGridLayout, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QWidgetAction,
    QListWidgetItem, QMenu, QMessageBox, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from ..camera_controls import Controls, Overlay, Recovery, LOCKED, elapsed
from ...hardware.cameras.folder_watch import PREVIEW_EXT, FolderWatcher, microscope_stem
from ..camera_feed import camera_feed, unavailable
from ..camera_snapshot import save_snapshot
from ..theme import icon
from ..recent_photos import RecentPhotos
from ..widgets.common import Card


class MicroscopePanel(Card):
    changed = Signal()
    flash = Signal()
    notice = Signal(str)
    enlarge = Signal()
    source_changed = Signal(bool)

    def __init__(self, ws, theme, settings, parent=None):
        super().__init__("Microscope", parent, margins=(5, 3, 5, 4), spacing=4)
        self.setMinimumSize(343, 198)
        self.ws = ws
        self.settings = settings
        self.watcher = FolderWatcher()
        self.current: Path | None = None
        self.feed = camera_feed()
        self.feed.changed.connect(self._feed_changed)
        self.clock = QTimer(self, interval=250, timeout=self._refresh)
        self.camera_timer = QTimer(self, interval=30, timeout=self._camera_frame)
        self.shutting_down = False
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
        self.theme = theme
        self.lost = self.failed = self.pending_nis = self.photo_mode = False
        self.feedback = ""
        self.feedback_timer = QTimer(self, singleShot=True, interval=2000, timeout=self._clear_feedback)
        self.header.setFixedHeight(26)
        self.header.layout().setContentsMargins(6, 0, 3, 0)
        self.controls = c = Controls(self, theme, self.toggle_movie)
        self.cell_button, self.pipette_button, self.note = c.cell, c.pipette, c.note
        self.pipette_button.clicked.connect(self.remember_context)
        self.note.textChanged.connect(self.remember_context)
        self.live, self.video_button, self.snapshot_button = c.live, c.record, c.snapshot
        self.exposure, self.gain, self.auto = c.exposure, c.gain, c.auto
        self.status = c.status
        self.fps = "— fps"
        self.video_button.setEnabled(False)
        self.snapshot_button.setEnabled(False)
        self.photo_writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Snapshot")
        self.photo_job = None
        self.photo_poll = QTimer(self, interval=30, timeout=self._poll_photo)
        self.remember_context()
        self._build_menu(theme)
        self._build_view(c)
        folder = settings.value("camera/folder")
        if folder and Path(folder).is_dir():
            self.watcher.set_folder(Path(folder))
        self.select_source(settings.value("camera/source") != "nis", persist=False)
        self.timer = QTimer(self, interval=1000, timeout=self._poll)
        self.timer.start()

    def _build_menu(self, theme):
        folder_icon = icon("folder", theme["text"])
        folder_icon.addPixmap(icon("folder", "#8994a2").pixmap(16), QIcon.Disabled)
        self.folder_action = QAction(folder_icon, "Open media folder", self)
        self.folder_action.setToolTip("Open last saved media folder")
        self.folder_action.triggered.connect(self.open_images)
        self.folder_button = self.add_tool(folder_icon, self.folder_action.toolTip())
        self.folder_button.setDefaultAction(self.folder_action)
        recent = self.settings.value("camera/lastMediaFolder", "", type=str)
        self.last_media_folder = Path(recent) if recent else None
        self.folder_action.setEnabled(bool(self.last_media_folder and self.last_media_folder.is_dir()))
        self.device_menu = menu_button = self.add_tool(icon("menu", theme["text"]), "Microscope menu")
        for tool in (self.folder_button, menu_button):
            tool.setIconSize(QSize(16, 16))
            tool.setFixedSize(28, 26)
            tool.setAccessibleName(tool.toolTip())
        menu_button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(menu_button)
        self.disconnect_action = QWidgetAction(menu)
        self.disconnect_action.setText("Disconnect camera")
        release = QToolButton(text="Disconnect camera")
        release.setStyleSheet("QToolButton {border:none;text-align:left;padding:0 10px 16px}"
                              "QToolButton:hover {background:#dce9fa}")
        release.setFixedSize(248, 42)
        subtitle = QLabel("Releases the camera so NIS can use it", release)
        subtitle.setStyleSheet("color:#788596;font-size:11px")
        subtitle.move(10, 22)
        release.clicked.connect(self.disconnect_action.trigger)
        self.disconnect_action.setDefaultWidget(release)
        self.disconnect_action.triggered.connect(menu.close)
        self.disconnect_action.triggered.connect(self.detach_live)
        menu.addAction(self.disconnect_action)
        menu.setToolTipsVisible(True)
        menu.addSeparator()
        self.sources = QActionGroup(menu)
        self.direct_action = menu.addAction("Source: Direct camera")
        self.nis_action = menu.addAction("Source: NIS window")
        for action, direct in ((self.direct_action, True), (self.nis_action, False)):
            self.sources.addAction(action)
            action.setCheckable(True)
            action.triggered.connect(lambda _, d=direct: self.select_source(d))
        menu.addSection("Live preview")
        self.region_action = menu.addAction("Select microscope image area…", self.choose_region)
        self.region_action.setEnabled(False)
        menu.addAction("Show full image", self.reset_region)
        menu.addSection("Photos")
        self.folder_choice = menu.addAction("Watch NIS save folder…", self.choose_folder)
        self.open_photo_action = menu.addAction("Open last imported photo", self.open_current)
        self.open_photo_action.setEnabled(False)
        menu.addSection("Manual import")
        menu.addAction("Import newest from watched folder", self.import_latest)
        self.file_choice = menu.addAction("Import image file…", self.import_file)
        menu_button.setMenu(menu)

    def window_menu(self, owner):
        # QWidgetAction's default widget can only belong to one menu.
        menu = QMenu(owner)
        dialogs = {self.region_action: self.choose_region, self.folder_choice: self.choose_folder,
                   self.file_choice: self.import_file}
        for action in self.device_menu.menu().actions():
            if action in dialogs:
                local = menu.addAction(action.text(), lambda checked=False, fn=dialogs[action]: fn(owner=owner))
            elif action is self.disconnect_action:
                local = menu.addAction(action.text(), action.trigger)
            else:
                menu.addAction(action)
                continue
            local.setEnabled(action.isEnabled())
            action.enabledChanged.connect(local.setEnabled)
        return menu

    def _build_view(self, c):
        self.view = QLabel()
        self.expand = QToolButton(self.view, text="⤢")
        self.expand.setToolTip("Microscope view (F8)")
        self.expand.setFixedSize(28, 26)
        self.expand.clicked.connect(lambda: self.enlarge.emit())
        self.view.installEventFilter(self)
        self.view.setAlignment(Qt.AlignCenter)
        self.view.setMinimumHeight(42)
        self.view.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.view.setStyleSheet("background: #293241; border-radius: 4px; color: #e4ebf4;")
        self.view.setWordWrap(True)
        self.overlay = Overlay(self.view, self)
        self.recovery = Recovery(self.view, self)
        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(2)
        grid.setColumnStretch(0, 1)
        grid.setRowStretch(1, 1)
        self.body.addLayout(grid)
        actions = QHBoxLayout()
        actions.setSpacing(4)
        actions.addWidget(self.live, 78)
        actions.addWidget(self.video_button, 87)
        grid.addLayout(actions, 0, 0)
        grid.addWidget(self.snapshot_button, 0, 1)
        grid.addWidget(self.view, 1, 0)
        sidebar = QWidget()
        sidebar.setFixedWidth(158)
        sidebar.setStyleSheet("QWidget {font-size:11px} QToolButton {padding:0 2px;min-height:0}"
                              "QLineEdit {padding:0 2px;min-height:20px}")
        grid.addWidget(sidebar, 1, 1)
        stack = QVBoxLayout(sidebar)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(2)
        self.camera_controls = QWidget()
        stack.addWidget(self.camera_controls)
        self.camera_controls.setEnabled(False)
        for parent, rows in ((self.camera_controls, [(QLabel("Exposure"), self.exposure),
                                                       (None, self.auto), (c.gain_label, self.gain)]),
                             (sidebar, [(self.cell_button, self.pipette_button)])):
            fields = QGridLayout()
            fields.setHorizontalSpacing(4)
            fields.setVerticalSpacing(1)
            fields.setContentsMargins(0, 0, 0, 0)
            if parent is sidebar:
                stack.addLayout(fields)
            else:
                parent.setLayout(fields)
            fields.setColumnMinimumWidth(0, 52)
            for i, (label, field) in enumerate(rows):
                if label:
                    label.setFixedSize(52, 24 if field in (self.exposure, self.gain) else 19)
                    fields.addWidget(label, i, 0)
                field.setFixedSize(102, 24 if field in (self.exposure, self.gain) else 19)
                fields.addWidget(field, i, 1)
        self.auto.setFixedHeight(16)
        self.note.setPlaceholderText("Note (optional)")
        self.note.setAccessibleName("Note")
        self.note.setFixedHeight(22)
        stack.addWidget(self.note)
        self.photos = RecentPhotos(self)
        stack.addWidget(self.photos, 1)
        self.photos_button = self.photos.button
        self.recent_photos = self.photos.list
        self.header.layout().insertWidget(1, self.status)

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
        self.note.setToolTip(f"Media filename: {stem}.tif")
        context = (exp.folder(), exp.experiment_id, exp.pipette, self.cell, stem, exp.media_index())
        if not self.contexts or self.contexts[-1] != context:
            if self.contexts and self.contexts[-1][:4] != context[:4]:
                self.finish_movie("Cell or pipette changed")
                if self.contexts[-1][:3] == context[:3] and self.ws.recording.active:
                    self.ws.recording.add_marker(self.ws.acquisition.next_index, "cell", self.ws.cell)
            self.context_times.append(time.time())
            self.contexts.append(context)
        self.changed.emit()

    def choose_cell(self, owner):
        number, ok = QInputDialog.getInt(owner, "Select Cell", "Cell number", self.cell, 1, 999999)
        if ok and number != self.cell:
            previous = self.cell
            self.cell = number
            self.note.clear()
            self.settings.setValue(self.cell_setting + "/number", number)
            self.remember_context()
            self.ws.add_event("Cell changed", f"Cell{previous} → Cell{number}", internal=True,
                              extra_info={"cell": f"Cell{number}"})

    def _feedback(self, text):
        self.feedback = text
        self.view.setToolTip(text)
        self.feedback_timer.start()
        self.notice.emit(text)
        self._refresh()

    def _clear_feedback(self):
        self.feedback = ""
        self.view.setToolTip("")
        self._refresh()

    def overlay_text(self):
        if self.feedback:
            return self.feedback, None
        if self.photo_mode and self.direct_active:
            return "Photo preview · Camera held by LDA", None
        if self.direct_active and self.feed.state == "live":
            ms = self.feed.info.get("exposure_ms") or 0
            now = time.monotonic_ns()
            age = (now - self.wait_ns) / 1e9
            if ms >= 1000:
                left = ms / 1000 - age
                return (f"Next frame in {left:.1f} s" if left > 0 else "Waiting for next frame…", age*1000/ms)
            if self.full_frame is not None:
                if now >= self.next_age_ns:
                    self.age_text = f"Age {int(age*1000)} ms"
                    self.next_age_ns = now + 250_000_000
                return self.age_text, None
        return "", None

    def set_shutting_down(self, closing):
        # Release and disk waits process events, including queued connection requests.
        self.shutting_down = closing
        self._refresh()

    def _refresh(self):
        busy = self.shutting_down or self.releasing or self.failed
        recording = self.movie is not None
        state = self.feed.state
        live = self.direct_active and state == "live"
        paused = self.direct_active and state == "paused"
        waiting = self.direct_active and state in ("starting", "pausing")
        reason = self.unavailable_reason if self.direct else ""
        locked = LOCKED if recording else ""
        self.sources.setEnabled(not (busy or recording))
        self.live.setEnabled(not (busy or recording or waiting or reason) and
                             (self.direct or self.nis_action.isEnabled()))
        self.live.setChecked(live or waiting or self.preview is not None)
        self.live.setText("Ⅱ Pause Live" if live else "Reconnect" if self.lost else
                          "Camera Live" if self.direct else "NIS Live")
        self.live.setToolTip(locked or (reason if self.direct else "Show a live copy of the NIS window."))
        self.disconnect_action.setEnabled(self.direct_active and not (busy or recording))
        for control in (self.disconnect_action, self.nis_action, self.direct_action, self.photos_button,
                        self.open_photo_action, self.recent_photos):
            control.setToolTip(locked or (reason if control is self.direct_action else ""))
        self.snapshot_button.setEnabled(live and self.photo_job is None and self.full_frame is not None)
        self.photos.setEnabled(not (recording or busy or waiting or self.lost))
        self.open_photo_action.setEnabled(bool(self.recent_photos.count()) and not recording)
        self.disconnect_action.defaultWidget().setToolTip(locked)
        seconds = self.video_elapsed
        self.controls.recording(seconds)
        if self.direct:
            status = ("Connection lost" if self.lost else "Release failed" if self.failed else
                      "Releasing camera…" if self.releasing else "Connecting…" if waiting else
                      "Connected · paused" if paused else "Disconnected")
            if live:
                prefix = f"REC {elapsed(seconds)}" if recording else "Live"
                status = f"{prefix} · {self.fps}"
            self.status.display(status)
        self.overlay.display(*self.overlay_text())
        self.recovery.display(self.lost, self.releasing, self.failed)
        self.changed.emit()

    def retry_release(self):
        self.failed = False
        self.releasing = True
        self.feed.retry()
        self._refresh()

    def _configure(self, method, value):
        if self.movie is None and self.direct_active and self.feed.state == "live":
            self.camera_controls.setEnabled(False)
            self.video_button.setEnabled(False)
            self.feed.configure(method, value)
            self.changed.emit()

    def _readback(self, info):
        ms = info.get("exposure_ms")
        # Single DS-Qi1Mc observation on 2026-12-14: 25 ms exposure, ~84 ms period.
        self.period_ms = ms + 60 if ms is not None else None
        self.intervals = deque(maxlen=9)
        self.controls.readback(info)
        self.fps = "— fps"
        self.wait_ns = time.monotonic_ns()
        self.next_age_ns = self.next_fps_ns = 0
        self.camera_controls.setEnabled(self.movie is None)
        self.period_anchor = None
        self.video_button.setEnabled(self.movie is not None or
                                     (self.full_frame is not None and bool(self.period_ms)))

    def select_source(self, direct, *, persist=True):
        if persist:
            if self.movie or self.releasing or self.failed or direct == self.direct:
                return
            if self.direct_active:
                self.pending_nis = True
                self.direct_action.setChecked(True)
                self.detach_live()
                return
            self.lost = False
            if direct != self.direct:
                self.detach_live()
            self.settings.setValue("camera/source", "camera-direct" if direct else "nis")
        self.direct = direct
        if not direct:
            self.photo_mode = False
        self.expand.setVisible(direct)
        self.source_changed.emit(direct)
        self.direct_action.setChecked(direct)
        self.nis_action.setChecked(not direct)
        self.unavailable_reason = reason = unavailable(self.ws.simulated)
        self.direct_action.setEnabled(not reason)
        self.direct_action.setToolTip(reason or "Camera Live")
        self.direct_action.setStatusTip(reason)
        self.nis_action.setEnabled(sys.platform == "win32" or self.ws.simulated)
        self.camera_controls.setVisible(direct)
        self.region_key, self.size_key = (("camera/directRegion", "camera/directSize") if direct
                                          else ("camera/nisRegion", "camera/nisWindowSize"))
        self.region = self.settings.value(self.region_key)
        self.region_size = self.settings.value(self.size_key)
        self.snapshot_button.setVisible(direct)
        if not direct:
            self._set_status("Idle")
        self._refresh()
        self._show_text()

    def _live_clicked(self, checked, owner=None):
        if self.shutting_down or self.movie or self.releasing or self.failed:
            return
        if not checked and self.direct_active:
            self.camera_timer.stop()
            self.camera_controls.setEnabled(False)
            self.video_button.setEnabled(False)
            self.region_action.setEnabled(False)
            self.feed.pause()
            self._refresh()
        elif not checked:
            self.detach_live()
        elif self.direct:
            self.connection_owner = owner or self.window()
            self._connect_camera()
        else:
            self.toggle_live(True)

    def _connect_camera(self, approved=frozenset()):
        if self.shutting_down:
            return
        if self.feed.state == "paused":
            self.feed.resume()
        elif not self.feed.start(self.ws.simulated, approved):
            self.live.setChecked(False)
            self.notice.emit("Wait for camera release.")
            return
        self.lost = self.photo_mode = False
        self.feedback = ""
        self.full_frame = None
        self.direct_active = True
        self.live.setChecked(True)
        self.recent_photos.clearSelection()
        self.frame_number = None
        self.view.setText(self.pause_message if self.pause_message is not None else "Connecting…")
        self._refresh()

    def _feed_changed(self, state, data):
        if not (self.direct_active or self.releasing):
            return
        if state == "live":
            self._readback(data)
            self.camera_timer.start()
            self._refresh()
            return
        if state == "paused":
            self._refresh()
            return
        if state == "lost":
            self.lost = True
            self.finish_movie("Connection lost")
            self.detach_live()
            return
        self.releasing = False
        self.failed = state == "failed"
        if self.failed:
            self.notice.emit(data)
            self._refresh()
            return
        self.detach_live()
        if self.pending_nis:
            self.pending_nis = False
            self.select_source(False)
        if state == "released" and not self.lost:
            self.notice.emit("Camera released. You can open NIS.")
        owner = getattr(self, "connection_owner", self.window())
        if not isValid(owner) or not owner.isVisible():
            owner = self.connection_owner = self.window()
        if state == "nis":
            box = QMessageBox(QMessageBox.Warning, "Camera Live", data, QMessageBox.Cancel, owner)
            switch = box.addButton("Use NIS window", QMessageBox.AcceptRole)
            box.exec()
            if box.clickedButton() == switch:
                self.select_source(False)
        elif state == "confirm":
            if QMessageBox.question(owner, "Camera Live",
                    f"DsU2.exe is running (PID {sorted(data)}). End it and connect?",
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
        elif self.photo_mode and self.current:
            self.show_image(self.current)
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
        if frame is None or frame.number < 0 or self.frame_number == frame.number:
            if self.direct_active and self.feed.state == "live":
                limit = max(3000, 3 * max(self.period_ms or 0, self.feed.info.get("exposure_ms") or 0))
                if time.monotonic_ns() - self.wait_ns > limit * 1e6:
                    self.feed.lost("frame watchdog timeout")
                else:
                    self.overlay.display(*self.overlay_text())
            return
        self.wait_ns = frame.arrival_ns
        self.frame_number = frame.number
        if self.period_anchor is not None:
            number, arrival = self.period_anchor
            if frame.number > number and frame.arrival_ns > arrival:
                # Normalize skipped frame numbers before taking the rolling median.
                self.intervals.append((frame.arrival_ns - arrival) / (frame.number - number) / 1e6)
                period = median(self.intervals)
                if len(self.intervals) >= 3 or self.period_ms is None:
                    self.period_ms = period
                if frame.arrival_ns >= self.next_fps_ns:
                    self.fps = f"{1000/period:.1f} fps"
                    self.next_fps_ns = frame.arrival_ns + 1_000_000_000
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
        self._draw(image)
        if self.direct_active:
            self._refresh()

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
        self.snapshot_button.setEnabled(False)
        self.flash.emit()
        self.changed.emit()
        self.photo_poll.start()

    def _poll_photo(self):
        if self.photo_job is None or not self.photo_job.done():
            return
        self.photo_poll.stop()
        job, self.photo_job = self.photo_job, None
        self._refresh()
        try:
            event = job.result()
        except Exception as exc:
            self._feedback(f"Snapshot failed: {exc}")
            return
        self.ws.bus.publish("event.added", event)
        self._add_photo(Path(event["image_file"]))
        self._feedback(f"✓ Saved {Path(event['image_file']).name}")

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
        if self.shutting_down or self.direct_active or self.preview is not None:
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
        self._refresh()
        self.preview_timer.start()
        try:        # start the separate encoder process now, so Record is ready when needed
            from ...hardware.cameras.movie_worker import shared_worker
            shared_worker().ensure()
        except Exception as exc:
            self.notice.emit(f"Video encoder unavailable: {exc}")

    def toggle_movie(self, *, dialog_parent=None):
        if getattr(self.window(), "_export_busy", lambda: False)():
            self.notice.emit("Finish or cancel export before recording video.")
            return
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
        name, accepted = QInputDialog.getText(dialog_parent or self.window(), "Record microscope video",
                                               f"File name in {directory}", text=suggested)
        self.controls.recording(None)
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
        self.clock.start()
        self._refresh()
        if not self.direct:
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
        self.clock.stop()
        if not self.direct:
            self._set_status("Live" if self.preview is not None else "Idle")
        self.camera_controls.setEnabled(self.direct_active)
        self._refresh()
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
                if reason == "Connection lost":
                    self._feedback(f"Recording stopped · saved {movie.path.name}")
                else:
                    self.notice.emit(f"Saved {movie.path.name}" + (f" · {reason}" if reason else ""))
            except (OSError, RuntimeError, sqlite3.Error) as exc:
                self._feedback(f"Recording stopped · write failed: {exc}" if reason == "Connection lost"
                               else f"Video {movie.path.name}: {exc}")
        self.finishing = still
        if not still:
            self.finish_timer.stop()

    def shutdown(self, timeout: float = 60.0):
        """Stop the preview, wait for videos to be written and close the encoder process."""
        from PySide6.QtWidgets import QApplication
        self.shutting_down = True
        self.detach_live()
        if not self.feed.shutdown(min(timeout, 4)):
            self.notice.emit("Camera release failed or timed out. Check the camera service.")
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

    def choose_region(self, *, owner=None):
        if self.movie is not None or self.full_frame is None:
            return
        from ..dialogs.nis_region import select_region
        frame = self.full_frame
        rect = select_region(frame, owner or self.window())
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
            self.controls.recording(self.video_elapsed)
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
        self.status.value = state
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
            self.photo_mode = False
            self.direct_active = False
            self.releasing = self.feed.state != "idle"
            self.camera_timer.stop()
            self.camera_controls.setEnabled(False)
            self.exposure.clear()
            self.gain.clear()
            self.fps = "— fps"
            self.auto.hide()
            self.controls.gain_label.setText("Gain")
            self.controls.gain_label.setToolTip("")
            self.feed.release()
        self.full_frame = None
        self.region_action.setEnabled(False)
        preview, self.preview = self.preview, None
        if preview is not None:
            preview.stop()
            preview.deleteLater()
        self.live.setChecked(False)
        self.view.clear()
        if not self.direct:
            self._set_status("Idle")
        self._refresh()
        if self.lost or self.releasing:
            return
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

    def choose_folder(self, *, owner=None):
        d = QFileDialog.getExistingDirectory(owner or self.window(), "Folder where the camera software saves images",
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
        item.setBackground(QColor("#d9eafe"))
        QTimer.singleShot(2000, self, lambda: self._unhighlight(item))
        item.setData(Qt.UserRole, str(saved))
        item.setToolTip(str(saved))
        self.recent_photos.insertItem(0, item)
        if self.recent_photos.count() > 20:
            self.recent_photos.takeItem(20)
        if not self.photo_mode and (self.direct_active or self.preview is not None or not selected):
            self.show_image(saved)

    def _unhighlight(self, item):
        for i in range(self.recent_photos.count()):
            if self.recent_photos.item(i) is item:
                item.setData(Qt.BackgroundRole, None)

    def import_latest(self):
        p = self.watcher.latest()
        if p is None:
            self.notice.emit("No image in the watched folder." if self.watcher.folder else "Choose a folder first.")
            return
        self._import(p)

    def import_file(self, *, owner=None):
        fn, _ = QFileDialog.getOpenFileName(owner or self.window(), "Import image", "",
                                            "Images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.nd2)")
        if fn:
            self._import(Path(fn))

    def select_photo(self, item):
        if self.movie is not None or self.releasing or self.failed:
            return
        path = Path(item.data(Qt.UserRole))
        # Photo display belongs to both direct-camera canvases, even offline.
        if self.direct:
            self.photo_mode = True
        if self.direct_active:
            self.feedback = ""
            if self.feed.state == "live":
                self._live_clicked(False)
            self._refresh()
            self.show_image(path)
        elif self.preview is not None:
            self.current = path
            self.detach_live()
        else:
            self.show_image(path)

    def show_image(self, path: Path):
        self.open_photo_action.setEnabled(self.movie is None)
        self.current = path
        if self.lost or self.releasing or self.failed:
            return
        if (self.direct_active and not self.photo_mode) or self.preview is not None:
            return
        self._pix = None
        if self.pause_message is not None and not self.photo_mode:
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
        self.changed.emit()

    def _fit(self):
        if (not (self.lost or self.releasing or self.failed) and self.pause_message is None
                and (not self.direct_active or self.photo_mode) and self.preview is None
                and getattr(self, "_pix", None) is not None and self.current is not None):
            self.view.setPixmap(self._pix.scaled(self.view.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def eventFilter(self, obj, event):
        if obj is self.view:
            if event.type() == event.Type.Resize:
                self.recovery.display(self.lost, self.releasing, self.failed)
                self.overlay.display(*self.overlay_text())
                if self.full_frame is not None and not self.photo_mode:
                    self._draw(self._crop(self.full_frame))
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
            self.open_photo(item)

    def open_photo(self, item):
        if self.movie is None:
            self.photos.dismiss()
            QDesktopServices.openUrl(QUrl.fromLocalFile(item.data(Qt.UserRole)))

    @staticmethod
    def media_folder(context):
        return context[5].parent / f"Cell{context[3]}" / f"Pipette-{context[2]:02d}"

    def remember_media_folder(self, path: Path):
        self.last_media_folder = path.parent
        self.settings.setValue("camera/lastMediaFolder", str(path.parent))
        self.folder_action.setEnabled(True)

    def open_images(self):
        folder = self.last_media_folder
        if folder and folder.is_dir() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            return
        self.notice.emit("Could not open the last saved media folder.")
