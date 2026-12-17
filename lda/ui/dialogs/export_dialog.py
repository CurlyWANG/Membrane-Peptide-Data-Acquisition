"""Modeless drive export. Only the GUI thread touches widgets and settings."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import asdict, replace
import json
from pathlib import Path
from threading import Event

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ...reports.experiment import generate_report
from ...storage.experiment_export import execute, prepare
from ...storage.export_sources import Layout, discover
from .export_targets import targets, key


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
    found = []
    for t in rows:
        try:
            folder = t.locate()
            volume = folder
            for _ in Path(t.relative).parts:
                volume = volume.parent
            found.append((replace(t, volume=str(volume)), f"Found · {folder}"))
        except (ValueError, OSError) as exc:
            found.append((t, str(exc)))
    warnings = []
    experiments = discover(layout, cancel=cancel, warnings=warnings)
    return experiments, found, warnings


def _reports(experiments, cancel):
    for exp in experiments:
        if cancel.is_set():
            break
        if exp.report:
            generate_report(exp.root, media_index=exp.media / "media_index.sqlite", experiment_name=exp.name)


def _add(widget, title, obj, checked):
    item = QListWidgetItem(title, widget)
    item.setData(Qt.UserRole, obj)
    item.setCheckState(Qt.Checked if checked else Qt.Unchecked)


def _checked(widget):
    return [widget.item(i).data(Qt.UserRole) for i in range(widget.count())
            if widget.item(i).checkState() == Qt.Checked]


class ExportDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.main = window
        self.setWindowTitle("Export experiments")
        self.resize(760, 580)
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Drive-export")
        self.cancel = Event()
        self.future = self.plans = None
        self.message = (0, "")
        self.experiments, self.targets = QListWidget(), QListWidget()
        self.results = QPlainTextEdit(readOnly=True)
        self.issues = QScrollArea(widgetResizable=True)
        self.issues.hide()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        for widget in (self.experiments, self.targets):
            widget.setWordWrap(True)
            widget.setTextElideMode(Qt.ElideNone)
        self.bar = QProgressBar()
        self.settings = QPushButton("Open settings…", clicked=self._settings)
        self.generate = QPushButton("Generate missing / outdated reports", clicked=self._generate)
        self.start = QPushButton("Export", clicked=self._start)
        self.stop = QPushButton("Close", clicked=self.reject)
        self.reload = QPushButton("Refresh", clicked=self.scan)
        body = QVBoxLayout(self)
        body.addWidget(QLabel("Experiments · selected by today’s recordings and media"))
        body.addWidget(self.experiments)
        body.addWidget(self.generate)
        body.addWidget(QLabel("Targets · select a row to open its settings"))
        body.addWidget(self.targets)
        body.addWidget(self.results)
        body.addWidget(self.issues)
        body.addWidget(self.status)
        body.addWidget(self.bar)
        actions = QHBoxLayout()
        for b in (self.settings, self.reload, self.start, self.stop):
            actions.addWidget(b)
        body.addLayout(actions)
        for w in (self.experiments, self.targets):
            w.itemChanged.connect(self.invalidate)
        self.timer = QTimer(self, interval=80, timeout=self.poll)
        self.timer.start()
        self.scan()

    def invalidate(self):
        self.plans = None
        self.start.setText("Export")
        self.results.clear()
        self.issues.hide()
        self.results.show()
        self._controls()

    def _controls(self):
        idle = self.future is None
        reason = blocked(self.main)
        if reason and self.plans is not None:
            self.plans = None
            self.start.setText("Export")
        for w in (self.experiments, self.targets, self.settings, self.reload):
            w.setEnabled(idle)
        exps = _checked(self.experiments)
        self.generate.setEnabled(idle and not reason and any(e.report for e in exps))
        self.start.setEnabled(idle and not reason and bool(exps and _checked(self.targets))
                              and (self.plans is None or any(not p.error for p in self.plans)))
        self.stop.setText("Close" if idle else "Cancel")
        if idle:
            self.status.setText(reason or ("Select experiments and targets." if not exps or not _checked(self.targets) else ""))

    def scan(self, *, replacements=None):
        em = self.main.ws.experiment
        self.layout = Layout(em.data_root.absolute(), em.media_index().parent.parent)
        self.mode = em.simulated
        self.chosen = {e.root for e in _checked(self.experiments)}
        replacements = replacements or {}
        self.selected = {replacements.get(t.id, t.id) for t in _checked(self.targets)}
        self.experiments.clear()
        self.targets.clear()
        self.invalidate()
        self._submit("Scanning", _scan, self.layout, targets(self.main.settings, em), self.cancel)

    def _settings(self):
        row = self.targets.currentItem()
        exp = self.experiments.currentItem()
        obj = exp.data(Qt.UserRole) if exp else next(iter(_checked(self.experiments)), None)
        example = (obj.name, obj.root.relative_to(obj.layout.data)) if obj else None
        self.main.open_settings(export_target=row.data(Qt.UserRole).id if row else "", example=example)

    def _show_issues(self, plans):
        groups = {}
        for plan in plans:
            messages = [f"Skipped · {plan.error}"] if plan.error else plan.warnings
            if messages:
                groups.setdefault(plan.target, []).append((plan.exp, messages))
        if not groups:
            return False
        panel = QWidget()
        layout = QVBoxLayout(panel)
        for target, entries in groups.items():
            row = QHBoxLayout()
            details = QLabel("\n".join(f"{target.name} / {exp.name} — {msg}"
                                       for exp, messages in entries for msg in messages))
            details.setTextFormat(Qt.PlainText)
            details.setWordWrap(True)
            details.setTextInteractionFlags(Qt.TextSelectableByMouse)
            row.addWidget(details, 1)
            button = QPushButton("Open settings…")
            button.setAccessibleName(f"Open settings for {target.name}")
            button.clicked.connect(lambda checked=False, t=target, e=entries[0][0]: self._focus_issue(t, e, True))
            row.addWidget(button)
            layout.addLayout(row)
        self.issues.setWidget(panel)
        self.results.hide()
        self.issues.show()
        first = next(iter(groups))
        self._focus_issue(first, groups[first][0][0], False)
        return True

    def _focus_issue(self, target, exp, open_settings):
        for widget, value in ((self.targets, target), (self.experiments, exp)):
            for i in range(widget.count()):
                if widget.item(i).data(Qt.UserRole) == value:
                    widget.setCurrentRow(i)
                    break
        if open_settings:
            self._settings()

    def _generate(self):
        if not self.future and not blocked(self.main):
            self._submit("Generating reports", _reports, _checked(self.experiments), self.cancel)

    def _start(self):
        if self.future or blocked(self.main):
            return
        if self.plans is None:
            self._submit("Checking", prepare, _checked(self.targets), _checked(self.experiments), self.cancel, self._progress)
        elif any(not p.error for p in self.plans):
            operator = self.main.ws.experiment.metadata["experiment"].get("operator", "")
            self._submit("Copying", execute, self.plans, self.cancel, operator, self._progress)

    def _submit(self, stage, fn, *args):
        self.issues.hide()
        self.results.show()
        self.stage = stage
        self.cancel.clear()
        self.message = (0, "")
        self.status.setText(stage + "…")
        self.future = self.worker.submit(fn, *args)
        self._controls()

    def _progress(self, percent, path):
        self.message = percent, path

    def poll(self):
        if not self.future:
            self._controls()
            return
        percent, path = self.message
        self.bar.setValue(percent)
        self.status.setText("Cancelling…" if self.cancel.is_set() else self.stage + " " + path)
        if not self.future.done():
            return
        future, self.future = self.future, None
        self.plans = None
        self.start.setText("Export")
        try:
            result = future.result()
            if self.stage == "Copying":
                self.results.setPlainText("\n".join(result))
                if not self.cancel.is_set():
                    self.bar.setValue(100)
            elif self.cancel.is_set():
                self.results.setPlainText("Cancelled.")
            elif self.stage == "Scanning":
                self._populate(*result)
            elif self.stage == "Generating reports":
                self.scan()
            else:
                self.plans = result
                if self._show_issues(result):
                    self.start.setText("Continue export" if any(not p.error for p in result) else "Export")
                else:
                    self._start()
        except CancelledError:
            self.results.setPlainText("Cancelled.")
        except Exception as exc:
            self.results.setPlainText(f"{exc} Check folders in Settings and refresh.")
        self._controls()

    def _populate(self, experiments, found, warnings):
        for exp in experiments:
            state = f" · Report {exp.report} — generate or continue" if exp.report else ""
            _add(self.experiments, exp.name + state, exp, exp.root in self.chosen if self.chosen else exp.today)
        for target, status in found:
            _add(self.targets, f"{target.name} · {status}", target, target.id in self.selected if self.selected else target.checked)
        self.targets.setCurrentRow(0)
        em = self.main.ws.experiment
        if self.mode == em.simulated:
            self.main.settings.setValue(key(em), json.dumps([asdict(t) for t, _ in found], ensure_ascii=False))
        if not found:
            warnings.append("No export targets. Open settings to add a folder.")
        elif not experiments:
            warnings.append("No experiments found. Check the data folder in Settings.")
        self.results.setPlainText("\n".join(warnings))

    def reject(self):
        if self.future:
            self.cancel.set()
        else:
            self.shutdown()
            super().reject()

    def shutdown(self):
        self.timer.stop()
        self.cancel.set()
        self.worker.shutdown(wait=False, cancel_futures=True)
