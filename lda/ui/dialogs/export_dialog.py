"""Modeless Windows export. Only the GUI thread touches widgets and settings."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import sys
from threading import Event

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QVBoxLayout)

from ...storage.experiment_export import ReportError, execute, prepare
from ...storage.export_sources import Layout, discover
from .export_targets import needs_review, targets, save_targets

WINDOWS = sys.platform == "win32"
WINDOWS_ONLY = "Export uses the Windows copy window and is available on Windows only."


def blocked(window):
    ws, scope = window.ws, window.microscope
    if ws.monitoring:
        return "Stop Monitoring before exporting."
    if ws.recording.active or not ws.recording.idle:
        return "Wait for recording and TDMS writing to finish."
    if scope.movie is not None or scope.finishing:
        return "Stop video and wait for encoding to finish."
    if scope.photo_job is not None:
        return "Wait for the photo to finish saving."
    if window.report_future is not None:
        return "Wait for report generation to finish."
    return ""


def _scan(layout, rows, cancel):
    found, warnings = [], []
    for t in rows:
        try:
            found.append((t.relocated(), ""))
        except (ValueError, OSError) as exc:
            found.append((t, str(exc)))
    experiments = discover(layout, cancel=cancel, warnings=warnings)
    return experiments, found, warnings


def _title(exp):
    state = {"": "up to date", "media-only": "unavailable (photos only)", "missing": "missing — will be created first",
             "outdated": "out of date — will be updated first"}[exp.report]
    return "\n".join((f"{exp.name} · report {state}", *exp.media_warnings))


def _add(widget, title, obj, checked):
    item = QListWidgetItem(title)
    item.setData(Qt.UserRole, obj)
    item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
    widget.addItem(item)
    return item


def _checked(widget):
    return [widget.item(i).data(Qt.UserRole) for i in range(widget.count())
            if widget.item(i).checkState() == Qt.Checked]


class ExportDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.main = window
        self.setWindowTitle("Export experiments")
        self.resize(760, 420)
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Drive-export")
        self.cancel = Event()
        self.future = None
        self.message = ""
        self.experiments, self.targets = QListWidget(), QListWidget()
        self.status = QLabel(wordWrap=True, textFormat=Qt.PlainText)
        for widget in (self.experiments, self.targets):
            widget.setWordWrap(True)
            widget.setTextElideMode(Qt.ElideNone)
        self.settings = QPushButton("Settings…", clicked=self._settings)
        self.start = QPushButton("Export", clicked=self._start)
        self.stop = QPushButton("Close", clicked=self.reject)
        self.reload = QPushButton("Refresh", clicked=self.scan)
        body = QVBoxLayout(self)
        body.addWidget(QLabel("Experiments · today’s are ticked"))
        body.addWidget(self.experiments)
        body.addWidget(QLabel("Copy to"))
        body.addWidget(self.targets)
        actions = QHBoxLayout()
        actions.addWidget(self.status, 1)
        for b in (self.settings, self.reload, self.stop, self.start):
            actions.addWidget(b)
        body.addLayout(actions)
        self.experiments.itemChanged.connect(self._selection)
        self.targets.itemChanged.connect(self._controls)
        self.timer = QTimer(self, interval=80, timeout=self.poll)
        self.timer.start()
        self.scan()

    def _selection(self):
        empty = not _checked(self.experiments)
        for i in range(self.targets.count()):
            item = self.targets.item(i)
            item.setHidden(empty == (item.data(Qt.UserRole) is not None))
        self._controls()

    def _controls(self):
        idle = self.future is None
        reason = blocked(self.main)
        for w in (self.experiments, self.targets, self.settings, self.reload, self.stop):
            w.setEnabled(idle)
        self.start.setEnabled(WINDOWS and idle and not reason and bool(_checked(self.experiments) and _checked(self.targets)))
        status = (reason if idle else "") or self.message
        if not WINDOWS:
            status = " ".join(filter(None, (WINDOWS_ONLY, status)))
        if needs_review(self.main.settings, self.main.ws.experiment):
            status = "Old backup settings migrated. Check both folders in Settings → Export. " + status
        self.status.setText(status.strip())

    def scan(self, *, replacements=None):
        em = self.main.ws.experiment
        layout = Layout(em.data_root.absolute(), em.media_index().parent.parent)
        self.mode = em.simulated
        self.chosen = {e.root for e in _checked(self.experiments)} if self.experiments.count() else None
        self.selected = {}
        for i in range(self.targets.count()):
            item = self.targets.item(i)
            if item.flags() & Qt.ItemIsEnabled:
                self.selected[item.data(Qt.UserRole).id] = item.checkState() == Qt.Checked
        self.experiments.clear()
        self.targets.clear()
        self._submit("Scanning", _scan, layout, targets(self.main.settings, em), self.cancel)

    def _settings(self):
        row = self.targets.currentItem()
        target = row.data(Qt.UserRole) if row else None
        exp = self.experiments.currentItem()
        obj = exp.data(Qt.UserRole) if exp else next(iter(_checked(self.experiments)), None)
        example = (obj.name, obj.root.relative_to(obj.layout.data)) if obj else None
        self.main.open_settings(export_target=target.id if target else "", example=example)

    def _start(self):
        if WINDOWS and not self.future and not blocked(self.main):
            self._submit("Generating reports", prepare, _checked(self.targets), _checked(self.experiments), self._progress)

    def _submit(self, stage, fn, *args):
        self.stage = stage
        self.message = stage + "…"
        self.future = self.worker.submit(fn, *args)
        self._controls()

    def _progress(self, message):
        self.message = message

    def poll(self):
        if not self.future or not self.future.done():
            self._controls()
            return
        future = self.future
        try:
            result = future.result()
            self.message = ""
            if self.stage == "Scanning":
                self._populate(*result)
            elif self.stage == "Generating reports":
                refreshed = {e.root: e for e in result.experiments}
                for i in range(self.experiments.count()):
                    item = self.experiments.item(i)
                    exp = item.data(Qt.UserRole)
                    if exp.root not in refreshed:
                        continue
                    exp = refreshed[exp.root]
                    if exp.root in result.updated:
                        exp = replace(exp, report="")
                    item.setData(Qt.UserRole, exp)
                    item.setText(_title(exp))
                if result.old_names:
                    self.timer.stop()
                    QMessageBox.information(self, "Export experiments",
                                            "备份盘上还有旧名字的文件夹：" + "、".join(map(str, result.old_names))
                                            + "。不会自动删除，需要的话请自己删。")
                    self.timer.start()
                self._submit("Copying", execute, result, self.cancel)
                return
            else:
                self.message = result
        except ReportError as exc:
            self.message = str(exc)
        except Exception as exc:
            self.message = f"{exc} Check folders in Settings and refresh."
        self.future = None
        self._controls()

    def _populate(self, experiments, found, warnings):
        for exp in experiments:
            checked = exp.root in self.chosen if self.chosen is not None else exp.today
            _add(self.experiments, _title(exp), exp, checked)
        for target, error in found:
            detail = error or f"Data → {target.data.path} · Photos → {target.photos.path}"
            checked = self.selected.get(target.id, target.checked)
            item = _add(self.targets, f"{target.name} · {detail}", target, checked and not error)
            if error:
                item.setFlags(Qt.NoItemFlags)
        hint = QListWidgetItem("Tick at least one experiment above first.", self.targets)
        hint.setFlags(Qt.NoItemFlags)
        self._selection()
        em = self.main.ws.experiment
        if self.mode == em.simulated:
            save_targets(self.main.settings, em, [t for t, _ in found])
        if not found:
            warnings.append("No backup locations. Open Settings to add one.")
        elif not experiments:
            warnings.append("No experiments found. Check the data folder in Settings.")
        shown = {w for exp in experiments for w in exp.media_warnings}
        self.message = "\n".join(w for w in warnings if w not in shown)

    def reject(self):
        if not self.future:
            self.shutdown()
            super().reject()

    def shutdown(self):
        self.timer.stop()
        self.cancel.set()
        self.worker.shutdown(wait=False, cancel_futures=True)
