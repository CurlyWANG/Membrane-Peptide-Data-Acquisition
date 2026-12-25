"""Quick viewer of the Data page: one recording at full length, read on a worker thread."""
from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem, QMenu, QMessageBox,
                               QProgressBar, QPushButton, QSizePolicy, QSplitter, QStackedWidget, QTabWidget, QToolButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ...storage.csv_export import CsvExportJob
from ...storage.file_notes import NoteTarget, report_shows_notes
from ...storage.tdms_reader import ExportCancelled
from ...storage.trace_overview import ReadCancelled
from ..panels.data_browser import recording_title, short_duration
from ..panels.recording_files import with_note_event
from ..panels.session_bar import FileNoteEdit
from ..widgets.common import ElidedLabel, file_label, label, pill, set_state
from ..widgets.trace_plots import TracePlots
from .recording_view import RecordingView, load_recording, read_range, read_whole, value_at

log = logging.getLogger(__name__)
OPEN_DELAY_MS = 120         # holding an arrow key opens only the file it stops at
RANGE_DELAY_MS = 80
POLL_MS = 20
EXPORT_STOP_S = 5           # closing waits this long for the export to delete its temporary file
PROGRESS_AFTER_S = .3       # shorter reads show no progress text
MIN_BINS = 1500
NARROW = 900                # below this width the I–V plot and Details go under the traces
NAME = Qt.UserRole + 1      # channel name; Qt.UserRole holds the channel key, None for stage positions
NO_FILE = "Select a recording on the left to view it.\nOpen other… browses files outside this experiment."
NOTE_HINT = "Note… (Enter to save)"
NO_NOTE = "Notes are only available for LDA recordings in an experiment folder"


@dataclass
class _Job:
    """One read for the worker. `call` gets should_stop and progress."""
    kind: str
    call: object
    stop: threading.Event = field(default_factory=threading.Event)
    started: float = field(default_factory=time.monotonic)
    fraction: float = 0.

    def run(self):
        return self.call(should_stop=self.stop.is_set, progress=partial(setattr, self, "fraction"))


def _amount(value, unit):
    """'152.5 pA', or '−3.1…152.5 pA' where one pixel holds several samples."""
    if value is None:
        return "—"
    low, high = (f"{v:.4g}" if unit == "mV" else f"{v:.1f}" for v in value)
    return (low if low == high else f"{low}…{high}").replace("-", "−") + (f" {unit}" if unit else "")


class DataViewer(QWidget):
    note_done = Signal()            # saved with Enter, or given up: the arrow keys go back to the file list
    message = Signal(str)           # for the status bar

    def __init__(self, theme, parent=None, embedded=False, notes=None, acquiring=lambda: False):
        """notes: Workstation, whose event log keeps the file notes. Without it the note box stays disabled.
        acquiring: whether data is being acquired; a CSV export then leaves time for it."""
        super().__init__(parent, Qt.Widget if embedded else Qt.Window)
        self.setWindowTitle("Data viewer")
        self.resize(1200, 760)
        self.theme = theme
        self.path: Path | None = None       # what the operator chose; `view` follows when it has been read
        self.view: RecordingView | None = None
        self.row = None                     # summary from the file list, shown until the file is read
        self.error = self.error_detail = ""     # why the file cannot be read; the library's own words
        self.recording = None               # path of the file being recorded
        self.partial = False                # read while it was still being recorded
        self.missing = False
        self.dialog = False                 # chosen in Open other…: a failure may show a message box
        self.ticked = set()                 # extra channels by name, remembered for this run
        self.main_key = None
        self.notes = notes
        self.note_target: NoteTarget | None = None
        self.note_failed = False            # the last attempt to save the text in the box did not work
        self._after_note = None             # what the operator wanted when an unsaved note stopped it
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="TDMS-view")
        self.future = None
        self.job = None
        self.pending = None
        self.acquiring = acquiring
        self.csv: CsvExportJob | None = None    # goes on when another file or page is opened
        self.csv_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="CSV-export")
        self.csv_poll = QTimer(self, interval=100, timeout=self._follow_export)
        self.poll = QTimer(self, interval=POLL_MS, timeout=self._finish_read)
        self._open_timer = QTimer(self, singleShot=True, interval=OPEN_DELAY_MS, timeout=self._load)
        self._range_timer = QTimer(self, singleShot=True, interval=RANGE_DELAY_MS, timeout=self._read_curves)

        self.title = ElidedLabel("No file open")
        self.title.setObjectName("pageTitle")
        self.simulated = pill("Simulated", "sim")
        self.status = pill("", "idle")
        self.info = ElidedLabel("")
        self.info.setObjectName("muted")
        open_b = QPushButton("Open file…", clicked=lambda: self.open_dialog())
        open_b.setVisible(not embedded)       # the Data page has its own "Open other…" next to the file list
        self.top = QHBoxLayout()
        for widget, stretch in ((open_b, 0), (self.title, 0), (self.simulated, 0), (self.status, 0), (self.info, 1)):
            self.top.addWidget(widget, stretch)

        self.note = FileNoteEdit()
        self.note.setAccessibleName("Note of the shown file")
        self.note.setPlaceholderText(NOTE_HINT)
        self.note.setEnabled(False)         # until a file is open
        self.note.returnPressed.connect(self._note_entered)
        self.note.editingFinished.connect(self._note_finished)
        self.note_problem = ElidedLabel("")
        self.note_problem.setObjectName("errorText")
        self.note_retry = QPushButton("Try again", clicked=self._retry_note)
        self.note_discard = QPushButton("Discard note", clicked=self.discard_note)
        for button in (self.note_retry, self.note_discard):
            button.setFocusPolicy(Qt.TabFocus)      # a click must not first take the focus, which saves the note
        self.note_bar = QWidget()           # not a dialog: Stop all has to stay within reach
        bar = QHBoxLayout(self.note_bar)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(self.note_problem, 1)
        bar.addWidget(self.note_retry)
        bar.addWidget(self.note_discard)
        self.note_bar.hide()
        self.note_row = QHBoxLayout()       # holds the note box while the viewer is narrow

        self.readout = label("—", "")
        self.readout.setTextFormat(Qt.RichText)
        self.readout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.readout.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.measured = QCheckBox("Measured V")
        self.measured.toggled.connect(self._measured_toggled)
        self.fit_b = QToolButton(text="Fit", clicked=self.fit)
        self.fit_b.setToolTip("Show the whole recording (or double-click the plot)")
        self.details_b = QToolButton(text="Details", checkable=True)
        self.details_b.setToolTip("Channels, metadata and markers")
        self.export_b = QToolButton(text="Export ▾")
        self.export_b.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.export_b)
        self.export_visible = menu.addAction("Visible range to CSV…", lambda: self._export(True))
        self.export_whole = menu.addAction("Whole file to CSV…", lambda: self._export(False))
        self.export_b.setMenu(menu)
        self.tools = QHBoxLayout()
        self.tools.addWidget(self.note, 1)
        self.tools.addWidget(self.readout, 1)
        for button in (self.measured, self.fit_b, self.details_b, self.export_b):
            button.setFocusPolicy(Qt.TabFocus)          # a click leaves the arrow keys with the file list
            if button is not self.measured:
                button.setObjectName("bar")
            self.tools.addWidget(button)
        self.export_text = label("", "")
        self.export_progress = QProgressBar(textVisible=False)
        self.export_progress.setFixedSize(80, 6)
        self.export_cancel = QToolButton(text="Cancel", objectName="bar", clicked=lambda: self.cancel_export())
        self.export_cancel.setFocusPolicy(Qt.TabFocus)
        self.export_running = QWidget()         # takes the place of the Export button
        running = QHBoxLayout(self.export_running)
        running.setContentsMargins(0, 0, 0, 0)
        for widget in (self.export_text, self.export_progress, self.export_cancel):
            running.addWidget(widget)
        self.export_running.hide()
        self.tools.addWidget(self.export_running)
        self.export_row = QHBoxLayout()     # holds the export progress while the viewer is narrow
        self.export_problem = ElidedLabel("")
        self.export_problem.setObjectName("errorText")
        self.export_bar = QWidget()
        problem = QHBoxLayout(self.export_bar)
        problem.setContentsMargins(0, 0, 0, 0)
        problem.addWidget(self.export_problem, 1)
        problem.addWidget(QPushButton("Close", clicked=self.export_bar.hide))
        self.export_bar.hide()

        self.charts = TracePlots(theme)
        self.charts.range_changed.connect(self._range_changed)
        self.charts.hovered.connect(self._show_values)
        self.charts.fit_requested.connect(self.fit)
        self.empty = label(NO_FILE, "")
        self.empty.setObjectName("emptyState")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        self.chart_stack = QStackedWidget()
        self.chart_stack.addWidget(self.empty)
        self.chart_stack.addWidget(self.charts)

        self.channels = QListWidget()
        self.channels.itemChanged.connect(self._channel_changed)
        self.meta = QTreeWidget()
        self.meta.setHeaderLabels(["Property", "Value"])
        self.meta.setColumnWidth(0, 170)
        self.meta_of = None
        self.markers = QListWidget()
        self.markers.itemDoubleClicked.connect(self._goto_marker)
        self.details = QTabWidget()
        self.details.setDocumentMode(True)
        for widget, name in ((self.channels, "Channels"), (self.meta, "Metadata"), (self.markers, "Markers")):
            self.details.addTab(widget, name)
        self.details.currentChanged.connect(lambda _: self._fill_metadata())
        self.details.hide()
        self.details_b.toggled.connect(self._show_details)
        self.split = QSplitter()
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self.chart_stack)
        self.split.addWidget(self.details)
        self.split.setStretchFactor(0, 1)
        self.split.setSizes([900, 300])

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.addLayout(self.top)
        lay.addLayout(self.note_row)
        lay.addLayout(self.tools)
        lay.addLayout(self.export_row)
        lay.addWidget(self.note_bar)
        lay.addWidget(self.export_bar)
        lay.addWidget(self.split, 1)
        self._show_header()

    # ---- state -----------------------------------------------------------
    @property
    def file(self):
        """Header, channels and markers of the drawn recording (already closed), or None."""
        return self.view.file if self.view else None

    @property
    def plots(self):
        """[(plot, channel, curve)] of the drawn sampled channels, the main plot first."""
        return self.charts.plots if self.view else []

    @property
    def gw(self):
        return self.charts.gw

    @property
    def busy(self):
        return self._open_timer.isActive() or self._range_timer.isActive() or self.future is not None \
            or self.pending is not None

    # ---- opening ---------------------------------------------------------
    def open_dialog(self, rows=None):
        """rows: summaries of the listed files by path text."""
        fn, _ = QFileDialog.getOpenFileName(self, "Open TDMS file", "", "TDMS files (*.tdms)")
        if fn:
            path = Path(fn)
            self.open(path, (rows or {}).get(str(path)), dialog=True)

    def open(self, path: Path, row=None, dialog=False):
        """Show path. The header changes at once; the traces follow from the worker thread.

        An edited note belongs to the file shown before: call flush_note() first.
        """
        path = Path(path)
        if path == self.path and not self._outdated():
            self.dialog |= dialog
            return
        self._cancel()
        self.path, self.row, self.view, self.dialog = path, row, None, dialog
        self.error = self.error_detail = ""
        self.partial = self.missing = False
        self.charts.set_dimmed(True)            # the previous traces stay, but clearly not as this file
        self.charts.show_cursor(None)
        if self.chart_stack.currentWidget() is self.empty:
            self.empty.setText("")
        self._fill_details()
        self._show_header()
        self._bind_note()
        self._open_timer.start()

    def _outdated(self):
        """Whether the chosen file has to be read again."""
        if self.error:
            return True
        if self.view is None:
            return False                        # still being read
        try:
            stat = self.path.stat()
        except OSError:
            return True
        return self.view.signature != (stat.st_mtime, stat.st_size)

    def _bins(self):
        return max(MIN_BINS, self.gw.width())

    def _load(self):
        self.partial = self.path == self.recording
        self._submit("open", partial(load_recording, self.path, self._bins(), self.main_key, set(self.ticked),
                                     self.measured.isChecked()))

    def _loaded(self, view):
        self.view = view
        if self.row:
            view.summary = replace(view.summary, note=self.row.note)
        self._fill_details()
        self._show_header()
        self._bind_note()
        if view.main is None:
            self.view_error("No samples in this file")      # it can be opened, so this is not an error
            return
        self.chart_stack.setCurrentWidget(self.charts)
        self.charts.set_dimmed(False)
        self._layout_plots()
        self.fit()

    def _failed(self, exc):
        self.error = f"Cannot read this file: {exc or type(exc).__name__}"
        self.error_detail = str(exc.__cause__ or "")
        self._show_header()
        self.view_error(self.error)
        if self.dialog:
            QMessageBox.warning(self, "Open file", f"Could not open {self.path.name}: {exc}")

    def view_error(self, text):
        self.empty.setText(text)
        self.chart_stack.setCurrentWidget(self.empty)

    def release(self):
        """Forget the open file, so that its folder can be renamed. The running read stops by itself."""
        self._cancel()
        self.path = self.view = self.row = None
        self.error = self.error_detail = ""
        self.partial = self.missing = False
        self._fill_details()
        self._show_header()
        self._bind_note()
        self.view_error(NO_FILE)

    def refresh_summary(self, row, recording, missing):
        """Follow the file list: a finished recording, or a file that left the list. Never reads the file again."""
        self.recording, self.missing = recording, missing
        if row is not None:
            self.row = row
            self._bind_note()
        self._show_header()

    # ---- note ------------------------------------------------------------
    def _bind_note(self):
        """Attach the note box to the chosen file. Text that is not saved yet stays with its own file."""
        if self.note.isModified() or self.note.composing:
            return
        # The list may have met this file while its header could not be read yet.
        listed = self.row if self.row and not self.row.error else None
        row = listed or (self.view.summary if self.view else self.row)
        target, text, hint = None, "", NO_NOTE if row else ""
        if self.notes and row and row.experiment and row.pipette is not None:
            target = NoteTarget(self.path, row.experiment, row.pipette)
            # A listed file is in an experiment folder. Elsewhere a note would create a stray event log.
            if not listed and not report_shows_notes(
                    target, self.notes.experiment.report_root(target.folder, target.experiment)):
                target = None
        if target:
            hint = "Saved with Enter or when you leave the field. The experiment report shows it."
            try:
                text = listed.note if listed else self.notes.experiment.file_note(target)
            except OSError as exc:
                log.warning("Could not read the note of %s", self.path, exc_info=True)
                target, hint = None, f"Cannot read the notes of this file: {exc}"
        self.note_target = target
        self.note.setEnabled(target is not None)
        self.note.setToolTip(hint)
        self.note.setPlaceholderText(NOTE_HINT if target or not hint else hint)
        if self.note.text() != text:
            self.note.setText(text)
            self.note.setCursorPosition(0)

    def save_note(self) -> bool:
        """Write the note if it was edited. After a failure the text stays, the reason is shown, returns False."""
        if self.note.composing:
            QGuiApplication.inputMethod().commit()
        if self.note.isModified() and self.note_target:
            target, text = self.note_target, " ".join(self.note.text().splitlines())   # pasted lines
            try:
                self.notes.save_file_note(target, text)
            except OSError as exc:
                reason = "the file was moved or deleted" if isinstance(exc, FileNotFoundError) else str(exc)
                self.note_problem.setText(f"Note not saved · {file_label(target.path.name)}: {reason}")
                self.note_problem.setToolTip(self.note_problem.text())
                self.note_failed = True
                self.note_bar.show()
                return False
            self.note.setModified(False)
            if self.row and self.row.path == target.path:
                self.row = replace(self.row, note=text)
        self._note_settled()
        return True

    def flush_note(self, then) -> bool:
        """Save before leaving the file. If that fails, `then` runs once the operator has settled the note."""
        if self.save_note():
            return True
        self._after_note = then
        self.note_discard.setText("Discard note and continue")
        self.note.setFocus()
        return False

    def discard_note(self):
        QGuiApplication.inputMethod().reset()
        self.note.composing = False
        self.note.setModified(False)
        then = self._after_note
        self._note_settled()
        self.note_done.emit()
        if then:
            then()

    def _retry_note(self):
        then = self._after_note
        if self.save_note():
            self.note_done.emit()
            if then:
                then()

    def _note_settled(self):
        self._after_note, self.note_failed = None, False
        self.note_bar.hide()
        self.note_discard.setText("Discard note")
        self._bind_note()

    def _note_entered(self):
        if not self.note.composing and self.save_note():    # Enter also picks a word in an input method
            self.note_done.emit()

    def _note_finished(self):
        if self.note_failed:
            return                          # the operator decides: try again, discard, Enter or another file
        if not (self.note.composing and self.note.hasFocus()) and self.note.isModified():
            self.save_note()

    def update_file_note(self, event):
        """Follow a note that was saved in another field."""
        if self.row:
            self.row = with_note_event(self.row, event)
        self._bind_note()

    # ---- worker ----------------------------------------------------------
    def _cancel(self):
        self._open_timer.stop()
        self._range_timer.stop()
        self.pending = None
        if self.job:
            self.job.stop.set()

    def _submit(self, kind, call):
        """Only the newest request counts: it replaces a waiting one and stops the running one."""
        if self.job:
            self.job.stop.set()
        self.pending = _Job(kind, call)
        self._start_read()

    def _start_read(self):
        if self.future is None and self.pending is not None:
            self.job, self.pending = self.pending, None
            self.future = self.worker.submit(self.job.run)
            self.poll.start()

    def _finish_read(self):
        if self.future is None:
            return
        job = self.job
        if not self.future.done():
            if not job.stop.is_set() and time.monotonic() - job.started > PROGRESS_AFTER_S:
                text = f"Loading… {job.fraction:.0%}" if job.fraction else "Loading…"
                self.charts.set_notice(text)
                if self.chart_stack.currentWidget() is self.empty:
                    self.empty.setText(text)
            return
        future, self.future, self.job = self.future, None, None
        self.poll.stop()
        if not job.stop.is_set():
            self.charts.set_notice("" if self.view is None or self.view.overview.low is not None
                                   else "No finite samples")
            try:
                result = future.result()
            except ReadCancelled:
                pass
            except Exception as exc:            # a damaged file can fail in many ways inside nptdms
                log.exception("Could not read %s", self.path)
                if job.kind == "open":
                    self._failed(exc)
                else:                           # the traces already drawn stay
                    self.charts.set_notice(f"Cannot read this file: {exc}")
            else:
                self._apply(job.kind, result)
        self._start_read()

    def _apply(self, kind, result):
        if kind == "open":
            self._loaded(result)
            return
        if kind == "whole":
            self.view.whole.update(result)
        self.charts.set_curves(result)
        voltage = self.view.measured
        if voltage and voltage.key in result and (kind == "whole" or voltage.key not in self.view.whole):
            # It was not there yet when the strip was fitted. A zoomed read shows only a part of it.
            self.charts.fit_strip(keep=kind == "range")

    # ---- traces ----------------------------------------------------------
    def _extras(self):
        view = self.view
        fixed = {ref.key for ref in (view.main, view.measured) if ref} | (
            {view.command.key} if view.has_strip else set())
        return [ref for ref in view.file.channels if ref.length and ref.key not in fixed and ref.name in self.ticked]

    def _layout_plots(self):
        view = self.view
        self.charts.show_view(view, {ref.key: self._color(ref) for ref in view.file.channels},
                              view.measured if self.measured.isChecked() else None, self._extras(),
                              [name for name in view.stages if name in self.ticked])
        self.charts.set_curves(view.whole)
        self._read_curves()
        self.charts.fit_strip()

    def _range_changed(self):
        if self.view and self.view.main:
            self._range_timer.start()

    def _read_curves(self):
        """Full length comes from memory; a zoomed range is read again so that single samples show."""
        job = self.pending or self.job
        if not self.plots or job and job.kind == "open":
            return
        view, refs = self.view, [ref for _, ref, _ in self.plots]
        x0, x1 = self.charts.visible()
        if view.whole_only or x0 <= 0 and x1 >= view.seconds:
            self.charts.set_curves(view.whole)
            unread = [ref for ref in refs if ref.key not in view.whole]
            if unread:
                self._submit("whole", partial(read_whole, self.path, unread, self._bins(), view.whole_only))
            else:
                self._cancel()
        else:
            self._submit("range", partial(read_range, self.path, refs, x0, x1, self._bins()))

    def fit(self):
        if self.plots:
            self.charts.set_curves(self.view.whole)     # the ranges come from the drawn data
            self.charts.fit()

    def _show_values(self, seconds):
        if seconds is None or not self.plots or not 0 <= seconds <= self.view.seconds:
            self.readout.setText("—")
            return
        main, command = self.view.main, self.view.command
        read = lambda ref: _amount(value_at(self.charts.drawn(ref.key), seconds, 1 / ref.rate), ref.unit)
        parts = [f"{seconds:.4f} s", f"<b>{read(main)}</b>"]
        if command and main is self.view.current:
            parts.append(read(command))
        self.readout.setText("&nbsp;&nbsp;".join(parts))

    def _color(self, ref):
        try:
            hw = self.file.json_prop("hardware_json", {})
            for c in hw.get("channels", []):
                if c.get("id") == ref.props.get("channel_id"):
                    return c.get("color", self.theme["accent"])
        except Exception:
            pass
        return self.theme["accent"]

    # ---- header ----------------------------------------------------------
    def _show_header(self):
        path, view = self.path, self.view
        row = view.summary if view else self.row
        for button in (self.fit_b, self.export_b):
            button.setEnabled(bool(view and view.main))
        # The tick stays as it is while the box is off, for the next file that has a command.
        self.measured.setEnabled(not view or view.has_strip and view.measured is not None)
        self.measured.setToolTip("Show the measured voltage with the command" if not view or view.has_strip
                                 else "No command channel to draw on")
        self.simulated.setVisible(bool(row and row.simulated))
        self.title.setToolTip(str(path) if path else "")
        if path is None:
            self.title.setText("No file open")
            self.info.setText("")
            self.status.hide()
            return
        title = recording_title(row) if row else file_label(path.name)
        if row and row.pipette is not None:
            title = f"P{row.pipette:02d} · {title}"
        self.title.setText(title)
        self._show_status(row)
        parts, tip = [], []
        if row:
            parts = [text for text in row.conditions.values() if text]
            parts += [f"α {row.alpha}"] if row.alpha else []
            if view and not view.file.is_lda and view.main:
                parts.append(f"{view.main.rate:,.0f} S/s")
            parts += [short_duration(row.duration), row.clock]
        if self.missing:
            parts.append("(file no longer in list)")
        self.info.setText(" · ".join(filter(None, parts)))
        if view and view.file.is_lda:
            props = view.file.props
            tip = [f"Recorded with {props.get('app_version', 'unknown')} · {props.get('app_commit', 'unknown')}"]
        self.info.setToolTip("\n".join([self.info.text(), *tip]))

    def _show_status(self, row):
        tip = ""
        if self.path == self.recording:
            text, state = "● still recording", "rec"
        elif self.error:
            text, state, tip = "▲ unreadable", "rec", "\n".join(filter(None, (self.error, self.error_detail)))
        elif self.partial:
            text, state = "▲ opened while recording", "armed"
            tip = "Opened while recording. Select the file again to load all of it."
        elif row is None:
            text, state = "", "idle"
        elif row.fault:
            text, state, tip = f"▲ {row.fault}", "rec", row.details     # the reason can be a whole sentence
        elif row.status == "external":
            text, state = "External TDMS file", "idle"
        elif row.status == "completed":
            text, state, tip = "✓", "ok", "Recording complete"
        else:
            text, state = row.status.replace("_", " "), "idle"
        self.status.setText(text)
        self.status.setToolTip(tip)
        self.status.setVisible(bool(text))
        set_state(self.status, state)
        self.status.setMinimumWidth(self.status.fontMetrics().horizontalAdvance(text) + 24)

    # ---- details ---------------------------------------------------------
    def _show_details(self, on):
        self.details.setVisible(on)
        self._share_space()
        self._fill_metadata()

    def _fill_details(self):
        """Channels and markers of the open file. Current and command are always drawn, so their ticks are fixed."""
        view, blocker = self.view, QSignalBlocker(self.channels)
        self.channels.clear()
        self.markers.clear()
        self._fill_metadata()
        if view is None:
            return
        fixed = (view.current, view.command) if view.current else ()
        for ref in view.file.channels:
            item = QListWidgetItem(f"{ref.group} / {ref.name}" + (f"  ({ref.unit})" if ref.unit else ""))
            item.setData(Qt.UserRole, ref.key)
            item.setData(NAME, ref.name)
            on = ref in fixed or ref is view.main or (
                view.has_strip and self.measured.isChecked() if ref is view.measured else ref.name in self.ticked)
            self._add_channel(item, on, ref.length and ref not in fixed and (view.has_strip or ref is not view.measured))
        for name in view.stages:
            item = QListWidgetItem(f"{name}  (µm)")
            item.setData(NAME, name)
            self._add_channel(item, name in self.ticked, view.main)
        rate = view.file.rate
        for m in view.file.markers:
            fs = view.file.marker_row(m)
            t = f"{fs / rate:9.4f} s" if fs is not None and rate else "      —"
            if fs is None and (m.get("file_sample") is not None or m.get("sample") is not None):
                t = "Unmapped (gap or invalid position)"
            item = QListWidgetItem(f"{t}   {m.get('kind', '')}: {m.get('label', '')}")
            item.setData(Qt.UserRole, fs)
            self.markers.addItem(item)
        del blocker

    def _add_channel(self, item, on, free):
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable if free else item.flags() & ~Qt.ItemIsUserCheckable)
        item.setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.channels.addItem(item)

    def _channel_changed(self, item):
        view, key, name = self.view, item.data(Qt.UserRole), item.data(NAME)
        on = item.checkState() == Qt.Checked
        if view.measured and key == view.measured.key:
            self.measured.setChecked(on)
            return
        if not view.current and key is not None:
            # A file without a known current: its first ticked channel is the main plot.
            keys = [self.channels.item(i).data(Qt.UserRole) for i in range(self.channels.count())
                    if self.channels.item(i).checkState() == Qt.Checked]
            first = next((k for k in keys if k is not None), None)
            if first is None:                   # something has to stay in the main plot
                with QSignalBlocker(self.channels):
                    item.setCheckState(Qt.Checked)
                return
            self.ticked = {ref.name for ref in view.file.channels if ref.key in keys} | (self.ticked & set(view.stages))
            if first != view.main.key:
                self.main_key = first
                self._load()
                return
        elif on:
            self.ticked.add(name)
        else:
            self.ticked.discard(name)
        self._layout_plots()

    def _measured_toggled(self, on):
        view = self.view
        if view is None or view.measured is None:
            return                              # remembered for the next file
        with QSignalBlocker(self.channels):
            for i in range(self.channels.count()):
                if self.channels.item(i).data(Qt.UserRole) == view.measured.key:
                    self.channels.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)
        if view.main:
            self._layout_plots()

    def _fill_metadata(self):
        """The property tree can hold thousands of rows; it is built only when it is looked at."""
        if self.meta_of is not self.view:
            self.meta.clear()
            self.meta_of = None
        if self.view is None or self.meta_of is self.view or self.details.isHidden() \
                or self.details.currentWidget() is not self.meta:
            return
        self.meta_of = self.view
        for k, v in sorted(self.file.props.items()):
            item = QTreeWidgetItem([k, ""])
            if isinstance(v, str) and v[:1] in ("[", "{"):
                try:
                    obj = json.loads(v)
                except ValueError:
                    item.setText(1, v)
                else:
                    item.setText(1, f"{type(obj).__name__} ({len(obj)})")
                    self._json_children(item, obj)
            else:
                item.setText(1, str(v))
            self.meta.addTopLevelItem(item)

    def _json_children(self, parent, obj, depth=0):
        if depth > 4:
            return
        items = obj.items() if isinstance(obj, dict) else enumerate(obj)
        for k, v in items:
            child = QTreeWidgetItem([str(k), "" if isinstance(v, (dict, list)) else str(v)])
            parent.addChild(child)
            if isinstance(v, (dict, list)):
                self._json_children(child, v, depth + 1)

    def _goto_marker(self, item):
        fs = item.data(Qt.UserRole)
        if fs is not None and self.plots:
            self.charts.center(fs / self.view.main.rate)

    # ---- export ----------------------------------------------------------
    def _export(self, visible):
        if not self.plots or self.csv:
            return
        path, refs = self.path, [ref for _, ref, _ in self.plots]
        rate = refs[0].rate
        start, end = 0, min(ref.length for ref in refs)     # rows need a value of every channel
        if visible:
            x0, x1 = self.charts.visible()
            start, end = max(0, int(x0 * rate)), min(end, int(x1 * rate))
            if start >= end:
                self._show_export_problem("Nothing in view to export")
                return
        fn, _ = QFileDialog.getSaveFileName(self, "Export CSV", str(path.with_suffix(".csv")), "CSV (*.csv)")
        if fn:
            self.start_export(CsvExportJob(path, fn, refs, start, end, self.acquiring))

    def _show_export_problem(self, text):
        self.export_problem.setText(text)
        self.export_problem.setToolTip(text)
        self.export_bar.show()

    def start_export(self, job):
        """Run one export in the background. A second one has to wait until this one is finished."""
        if self.csv:
            return
        self.csv = job
        job.future = self.csv_worker.submit(job.run)
        self.export_bar.hide()
        self.export_b.hide()
        self.export_text.setToolTip(f"{job.source}\n→ {job.target}")
        self._follow_export()
        self.export_running.show()
        self.csv_poll.start()

    def cancel_export(self):
        if self.csv:
            self.csv.cancel()
            self._follow_export()

    def _follow_export(self):
        job = self.csv
        if job is None:
            return
        if not job.future.done():
            number = job.source.stem.split("-", 1)[0]
            name = number if number.isdecimal() else self.fontMetrics().elidedText(job.source.stem, Qt.ElideRight, 90)
            self.export_text.setText("Cancelling…" if job.cancelled else f"Exporting {name}… {job.fraction:.0%}")
            self.export_progress.setValue(int(100 * job.fraction))
            self.export_cancel.setEnabled(not job.cancelled)
            return
        self.csv = None
        self.csv_poll.stop()
        self.export_running.hide()
        self.export_b.show()
        try:
            rows = job.future.result()
        except ExportCancelled:
            self.message.emit(f"CSV export cancelled. {job.target.name} was not written.")
        except Exception as exc:                # a damaged recording can fail in many ways inside nptdms
            log.exception("Could not export %s", job.source)
            reason = getattr(exc, "strerror", None) or str(exc) or type(exc).__name__
            text = f"CSV export failed · {job.target.name}: {reason}"
            self._show_export_problem(text)
            self.message.emit(text)
        else:
            self.message.emit(f"Wrote {rows:,} rows to {job.target}")

    # ---- window ----------------------------------------------------------
    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.width() < NARROW
        way = Qt.Vertical if narrow else Qt.Horizontal
        if narrow != (self.note_row.count() > 0):
            if narrow:
                self.note_row.addWidget(self.note)
                self.export_row.addWidget(self.export_running, 0, Qt.AlignRight)
            else:
                self.tools.addWidget(self.export_running)
                self.tools.insertWidget(0, self.note, 1)
        if self.split.orientation() != way:
            self.split.setOrientation(way)
            self.charts.setOrientation(way)
            self._share_space()

    def _share_space(self):
        """Below each other there is no room for traces, I–V plot and Details, so Details replaces the I–V plot."""
        narrow = self.split.orientation() == Qt.Vertical
        self.charts.set_iv_allowed(not (narrow and self.details_b.isChecked()))
        # Sizes have to add up to the real space: Qt takes any excess from the traces alone.
        space = self.split.height() if narrow else self.split.width()
        details = round(space * .35) if narrow else 300
        self.split.setSizes([space - details, details])

    def closeEvent(self, e):
        self._cancel()
        self.poll.stop()
        self.worker.shutdown(wait=False, cancel_futures=True)
        self.csv_poll.stop()
        if self.csv:
            self.csv.cancel()
            wait([self.csv.future], timeout=EXPORT_STOP_S)
            self.csv = None
        self.csv_worker.shutdown(wait=False, cancel_futures=True)
        self.path = self.view = None
        self.charts.release()
        super().closeEvent(e)
