"""Bottom tabs other than Quick Control: Protocol Builder, Protocol Library, Recording, Metadata."""
from __future__ import annotations

from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QTableWidget, QTableWidgetItem, QProgressBar, QHeaderView, QAbstractItemView, QRadioButton, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGridLayout,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ...core.workstation import WorkstationError
from ...protocols.models import END_BEHAVIORS, SEGMENT_LABELS, SEGMENT_SPECS, Protocol, Segment
from ...protocols.waveform_generator import preview, total_samples
from ...storage.metadata import GROUP_LABELS, METADATA_SCHEMA
from ...storage.file_notes import NoteTarget
from ..theme import icon
from ..widgets.common import Card, ComboBox, StateButton, file_label, fmt_duration, ispin, label, spin


def _form():
    f = QFormLayout()
    f.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    f.setHorizontalSpacing(10)
    f.setVerticalSpacing(6)
    return f


# ===========================================================================
class BuilderTab(QWidget):
    stored = Signal(str)

    def __init__(self, ws, theme, parent=None):
        super().__init__(parent)
        self.ws, self.theme = ws, theme
        self.protocol = Protocol(name="Untitled protocol", segments=[
            Segment("hold", {"level": 0, "duration": 0.5}),
            Segment("ramp", {"start": -100, "end": 100, "duration": 2}),
            Segment("hold", {"level": 0, "duration": 0.5})])
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(10)

        left = Card("Segments")
        self.name = ComboBox()
        self.name.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.name.setMinimumContentsLength(14)
        self.name.activated.connect(self._load_selected)
        save, save_as, new = QPushButton("Save"), QPushButton("Save as…"), QPushButton("New")
        save.setObjectName("primary")
        save.clicked.connect(self.save)
        save_as.clicked.connect(self.save_as)
        new.clicked.connect(self.new)
        top = QHBoxLayout()
        top.addWidget(self.name, 1)
        for b in (save, save_as, new):
            top.addWidget(b)
        left.body.addLayout(top)
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.model().rowsMoved.connect(self._rows_moved)
        self.list.currentRowChanged.connect(self._select)
        left.body.addWidget(self.list, 1)
        sb = QHBoxLayout()
        addb = QToolButton(text="Add", objectName="bar")
        addb.setPopupMode(QToolButton.InstantPopup)
        am = QMenu(addb)
        for k in SEGMENT_SPECS:
            am.addAction(SEGMENT_LABELS[k], lambda kk=k: self._add(kk))
        addb.setMenu(am)
        sb.addWidget(addb)
        for text, fn in (("Duplicate", self._dup), ("Delete", self._del), ("Up", lambda: self._move(-1)),
                         ("Down", lambda: self._move(1))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            sb.addWidget(b)
        sb.addStretch(1)
        left.body.addLayout(sb)
        lay.addWidget(left, 3)

        mid = Card("Segment")
        self.editor = QWidget()
        self.editor_form = _form()
        self.editor.setLayout(self.editor_form)
        mid.body.addWidget(self.editor)
        mid.body.addStretch(1)
        f = _form()
        self.channel = ComboBox()
        self.channel.currentIndexChanged.connect(self._channel_changed)
        self.end = ComboBox()
        for k, v in END_BEHAVIORS.items():
            self.end.addItem(v, k)
        self.end_value = spin(0.0, decimals=2)
        self.end.currentIndexChanged.connect(self._end_changed)
        self.end_value.valueChanged.connect(self._end_changed)
        f.addRow("Output Channel", self.channel)
        f.addRow("Afterwards", self.end)
        f.addRow("End value", self.end_value)
        mid.body.addLayout(f)
        lay.addWidget(mid, 2)

        right = Card("Preview")
        self.plot = pg.PlotWidget()
        self.plot.setBackground(theme["plot_bg"])
        self.plot.setMouseEnabled(False, False)
        self.plot.hideButtons()
        self.plot.setMenuEnabled(False)
        pen = pg.mkPen(theme["accent"], width=1)
        pen.setCosmetic(True)
        self.curve = self.plot.plot([], [], pen=pen)
        right.body.addWidget(self.plot, 1)
        self.info = label("", "muted")
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        right.body.addWidget(self.info)
        rr = QHBoxLayout()
        self.record = QCheckBox("Save")
        self.record.setToolTip("Save the inputs for exactly the protocol's duration to a new TDMS file")
        self.record.setChecked(True)
        self.run_b = StateButton("Run + Save", labels=("Run (no file)",), objectName="run")
        self.record.toggled.connect(lambda on: self.run_b.setText("Run + Save" if on else "Run (no file)"))
        self.run_b.setIcon(icon("play", theme["ok"]))
        self.run_b.clicked.connect(self.run)
        rr.addWidget(self.record)
        rr.addStretch(1)
        rr.addWidget(self.run_b)
        right.body.addLayout(rr)
        self.msg = label("", "errorText", wrap=True)
        right.body.addWidget(self.msg)
        lay.addWidget(right, 4)
        self._timer = QTimer(self, singleShot=True, interval=150, timeout=self.update_preview)
        self.refresh_names()
        self._show()

    # ---- library integration --------------------------------------------------
    def configure(self, profile):
        self._fill_channels(self.protocol.output_channel or profile.amplifier.command_channel)
        self._timer.start()

    def _fill_channels(self, want: str):
        """Channel list of the current profile; a protocol's channel that is not configured is shown
        as such (and refused at run time) instead of being silently replaced."""
        profile = self.ws.profile
        self.channel.blockSignals(True)
        self.channel.clear()
        for c in profile.outputs():
            name = "Command voltage" if c.id == profile.amplifier.command_channel else c.name
            self.channel.addItem(f"{name} ({c.physical.upper()}, {c.unit})", c.id)
        i = self.channel.findData(want) if want else -1
        if want and i < 0:
            self.channel.addItem(f"{want} (not configured)", want)
            i = self.channel.count() - 1
        self.channel.setCurrentIndex(max(0, i))
        self.channel.blockSignals(False)
        self.protocol.output_channel = self.channel.currentData() or ""

    def _channel_changed(self, *_):
        self.protocol.output_channel = self.channel.currentData() or ""
        self._timer.start()

    @property
    def unit(self):
        c = self.ws.profile.channel(self.channel.currentData() or "")
        return c.unit if c else ""

    def refresh_names(self):
        lib = self.ws.library
        self.name.blockSignals(True)
        self.name.clear()
        names, favs = lib.names(), lib.favorites()
        if self.protocol.name not in names:
            self.name.addItem(f"{self.protocol.name} (unsaved)", None)
        for n in names:
            self.name.addItem(("★ " if n in favs else "") + n, n)
        self.name.setCurrentIndex(max(0, self.name.findData(self.protocol.name)))
        self.name.blockSignals(False)

    def _load_selected(self, _i):
        n = self.name.currentData()
        if n:
            self.load(self.ws.library.load(n))

    def load(self, p: Protocol):
        self.protocol = p.copy()
        self.record.setChecked(p.record)
        self._fill_channels(p.output_channel)
        self.refresh_names()
        self._show()

    def new(self):
        self.load(Protocol(name="Untitled protocol", segments=[Segment("hold", {"level": 0, "duration": 1})]))

    def is_unnamed(self) -> bool:
        return self.protocol.name.startswith("Untitled")

    def save(self):
        if self.is_unnamed():
            return self.save_as()
        self._store()

    def save_as(self):
        name, ok = QInputDialog.getText(self, "Save protocol", "Name", text=self.protocol.name)
        if ok and name.strip():
            if self.ws.library.exists(name.strip()) and QMessageBox.question(
                    self, "Replace protocol", f"Replace the saved protocol '{name.strip()}'?") != QMessageBox.Yes:
                return
            self.protocol.name = name.strip()
            self._store()

    def _store(self):
        p = self.current()                      # exactly what Run would execute
        self.ws.library.save(p)
        self.stored.emit(p.name)
        self.protocol = p
        self.refresh_names()
        self.msg.setText("")
        self.info.setText(f"Saved '{self.protocol.name}' (version {self.protocol.version}).")

    # ---- segments -----------------------------------------------------------------
    def _show(self, select=0):
        self.list.blockSignals(True)
        self.list.clear()
        for i, s in enumerate(self.protocol.segments, 1):
            QListWidgetItem(f"{i}.  {s.describe(self.unit)}", self.list)
        self.list.blockSignals(False)
        for w, v in ((self.end, None), (self.end_value, None)):
            w.blockSignals(True)
        self.end.setCurrentIndex(max(0, self.end.findData(self.protocol.end_behavior)))
        self.end_value.setValue(self.protocol.end_value)
        self.end.blockSignals(False)
        self.end_value.blockSignals(False)
        self.end_value.setEnabled(self.protocol.end_behavior == "defined")
        if self.protocol.segments:
            self.list.setCurrentRow(min(select, len(self.protocol.segments) - 1))
        else:
            self._select(-1)
        self._timer.start()

    def _relabel(self):
        for i, s in enumerate(self.protocol.segments):
            it = self.list.item(i)
            if it:
                it.setText(f"{i + 1}.  {s.describe(self.unit)}")

    def _select(self, row):
        while self.editor_form.rowCount():
            self.editor_form.removeRow(0)
        if not 0 <= row < len(self.protocol.segments):
            return
        seg = self.protocol.segments[row]
        self.editor_form.addRow(label(f"{row + 1}. {SEGMENT_LABELS[seg.type]}", "section"))
        for key, lbl, kind, _d in SEGMENT_SPECS[seg.type]:
            if kind == "int":
                w = ispin(int(seg.params[key]), 1, 1_000_000)
            elif kind == "time":
                w = spin(seg.p(key), lo=0, hi=86400, decimals=4, suffix="s")
            elif kind == "freq":
                w = spin(seg.p(key), lo=0.0001, hi=1e6, decimals=4, suffix="Hz")
            elif kind == "pct":
                w = spin(seg.p(key), lo=0, hi=100, decimals=1, suffix="%")
            elif kind == "deg":
                w = spin(seg.p(key), lo=-360, hi=360, decimals=1, suffix="°")
            else:
                w = spin(seg.p(key), decimals=3, suffix=self.unit)
            w.valueChanged.connect(lambda v, k=key, s=seg: self._param(s, k, v))
            self.editor_form.addRow(lbl, w)

    def _param(self, seg, key, v):
        seg.params[key] = v
        self._relabel()
        self._timer.start()

    def _add(self, kind):
        row = self.list.currentRow()
        pos = row + 1 if row >= 0 else len(self.protocol.segments)
        self.protocol.segments.insert(pos, Segment(kind))
        self._show(pos)

    def _dup(self):
        row = self.list.currentRow()
        if row >= 0:
            s = self.protocol.segments[row]
            self.protocol.segments.insert(row + 1, Segment(s.type, dict(s.params)))
            self._show(row + 1)

    def _del(self):
        row = self.list.currentRow()
        if row >= 0:
            del self.protocol.segments[row]
            self._show(max(0, row - 1))

    def _move(self, d):
        row, segs = self.list.currentRow(), self.protocol.segments
        if 0 <= row < len(segs) and 0 <= row + d < len(segs):
            segs[row], segs[row + d] = segs[row + d], segs[row]
            self._show(row + d)

    def _rows_moved(self, *_):
        order = [int(self.list.item(i).text().split(".", 1)[0]) - 1 for i in range(self.list.count())]
        self.protocol.segments = [self.protocol.segments[i] for i in order]
        self._show(self.list.currentRow())

    def _end_changed(self, *_):
        self.protocol.end_behavior = self.end.currentData()
        self.protocol.end_value = self.end_value.value()
        self.end_value.setEnabled(self.protocol.end_behavior == "defined")
        self._timer.start()

    def update_preview(self):
        rate = self.ws.profile.sample_rate
        try:
            p = self.current()
            n = total_samples(p, rate)
            end = p.end_value if p.end_behavior == "defined" else 0.0 if p.end_behavior == "zero" else None
            t, y = preview(p, rate, points=1500, end_value=end)
            self.curve.setData(t, y)
            lo, hi = p.value_range()
            self.info.setText(f"{fmt_duration(n / rate)}   {n:,} samples per channel   range {lo:g} … {hi:g} {self.unit}")
        except Exception as exc:
            self.curve.setData([], [])
            self.info.setText(f"Cannot preview: {exc}")

    def current(self) -> Protocol:
        p = self.protocol.copy()
        p.output_channel = self.channel.currentData() or ""
        p.record = self.record.isChecked()
        return p

    def run(self):
        p = self.current()
        p.trial_type = self.ws.trial_type
        if self.ws.profile.channel(p.output_channel) is None:
            self.msg.setText(f"Output channel '{p.output_channel}' is not configured in this hardware profile.")
            return
        try:
            self.ws.run_protocol(p)
            self.msg.setText("")
        except WorkstationError as exc:
            self.msg.setText(str(exc))

    def update_state(self, armed, active):
        self.run_b.setEnabled(armed and not active)


# ===========================================================================
class LibraryTab(QWidget):
    refreshed = Signal()
    open_in_builder = Signal(object)
    run_protocol = Signal(object)

    def __init__(self, ws, theme, parent=None):
        super().__init__(parent)
        self.ws = ws
        self.lib = ws.library
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(10)
        card = Card("Saved protocols")
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda *_: self._open())
        self.list.currentRowChanged.connect(self._show)
        self.search = QLineEdit(placeholderText="Filter protocols…")
        self.search.textChanged.connect(self._filter)
        card.body.addWidget(self.search)
        card.body.addWidget(self.list, 1)
        card.setToolTip(str(self.lib.folder))
        lay.addWidget(card, 3)
        options = QToolButton(text="Actions", objectName="bar")
        options.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(options)
        for title, fn in (("Open in Builder", self._open), ("Run", self._run),
                          ("Favourite", self._fav), ("Duplicate", self._dup),
                          ("Rename…", self._rename), ("Delete", self._delete), ("Export…", self._export)):
            menu.addAction(title, fn)
        options.setMenu(menu)
        card._hl.addWidget(QPushButton("Import…", clicked=self._import))
        card._hl.addWidget(options)
        self.back_b = QPushButton("Return to 0 mV", clicked=self._return_ramp)
        card.body.addWidget(self.back_b)
        self.back_b.hide()
        self.refresh()

    def refresh(self, select=None):
        self.list.clear()
        favs = self.lib.favorites()
        for n in self.lib.names():
            it = QListWidgetItem(("★  " if n in favs else "    ") + n)
            it.setData(256, n)
            it.setToolTip(n)
            self.list.addItem(it)
            if n == select:
                self.list.setCurrentItem(it)

        self._filter(self.search.text())
        self.refreshed.emit()

    def _filter(self, text):
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(text.casefold() not in item.text().casefold())

    def _name(self):
        it = self.list.currentItem()
        return it.data(256) if it else None

    def _show(self, *_):
        n = self._name()
        self.back_b.hide()
        if not n:
            return
        p = self.lib.load(n)
        ch = self.ws.profile.channel(p.output_channel)
        ramp_hold = (len(p.segments) == 1 and p.segments[0].type == "ramp" and
                     p.segments[0].p("start") == 0 and p.end_behavior == "hold")
        self.back_b.setVisible(bool(ramp_hold and ch and ch.unit == "mV"))
        segs = "\n".join(f"• {s.describe()}" for s in p.segments[:8]) + ("\n…" if len(p.segments) > 8 else "")
        self.list.currentItem().setToolTip(f"{p.name}\nVersion {p.version}, modified {p.modified or '—'}\n"
                            f"Afterwards: {END_BEHAVIORS.get(p.end_behavior, p.end_behavior)}\n"
                            f"Record with protocol: {'yes' if p.record else 'no'}\n\n{segs}")

    def _open(self):
        n = self._name()
        if n:
            self.open_in_builder.emit(self.lib.load(n))

    def _run(self):
        n = self._name()
        if n:
            self.run_protocol.emit(self.lib.load(n))

    def _return_ramp(self):
        name = self._name()
        if not name:
            return
        outbound = self.lib.load(name)
        channel = outbound.output_channel
        start = self.ws.output.hold_value(channel)
        back = Protocol(name=f"Return {start:g} mV to 0 mV", output_channel=channel,
                        segments=[Segment("ramp", {"start": start, "end": 0,
                                                   "duration": outbound.segments[0].duration})],
                        end_behavior="zero", record=outbound.record, trial_type=outbound.trial_type)
        self.run_protocol.emit(back)

    def _fav(self):
        n = self._name()
        if n:
            self.lib.set_favorite(n, n not in self.lib.favorites())
            self.refresh(n)

    def _dup(self):
        n = self._name()
        if n:
            self.refresh(self.lib.duplicate(n))

    def _rename(self):
        n = self._name()
        if n:
            new, ok = QInputDialog.getText(self, "Rename protocol", "New name", text=n)
            if ok and new.strip() and new.strip() != n:
                try:
                    self.lib.rename(n, new.strip())
                    self.refresh(new.strip())
                except FileExistsError as exc:
                    QMessageBox.warning(self, "Rename protocol", str(exc))

    def _delete(self):
        n = self._name()
        if n and QMessageBox.question(self, "Delete protocol", f"Delete '{n}' from the library?") == QMessageBox.Yes:
            self.lib.delete(n)
            self.refresh()

    def _import(self):
        fn, _ = QFileDialog.getOpenFileName(self, "Import protocol", "", "Protocol (*.json)")
        if fn:
            try:
                self.refresh(self.lib.import_file(Path(fn)))
            except Exception as exc:
                QMessageBox.warning(self, "Import protocol", f"Could not import: {exc}")

    def _export(self):
        n = self._name()
        if n:
            fn, _ = QFileDialog.getSaveFileName(self, "Export protocol", f"{n}.json", "Protocol (*.json)")
            if fn:
                self.lib.export_file(n, Path(fn))


# ===========================================================================
class RecordingTab(QWidget):
    open_file = Signal(object)
    files_requested = Signal()
    FILE_HEADERS = ("File", "Note", "Type", "Duration", "Size", "Time")
    NOTE_COLUMN = FILE_HEADERS.index("Note")

    def __init__(self, ws, theme, parent=None):
        super().__init__(parent)
        self.ws = ws
        o = ws.record_options
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(10)
        opt = Card("Recording mode")
        self.mode_form = f = _form()
        self.mode = ComboBox()
        for k, v in (("continuous", "Continuous (until stopped)"), ("timed", "Timed"), ("segmented", "Timed series (no gaps)"), ("repeated", "Repeated")):
            self.mode.addItem(v, k)
        self.mode.setCurrentIndex(max(0, self.mode.findData(o.mode)))
        self.mode_buttons = []
        for i, description in enumerate(("One file until Stop", "One fixed-length file", "Consecutive files", "Pause between files")):
            radio = QRadioButton(self.mode.itemText(i).split(" (")[0] + "  ·  " + description)
            radio.setChecked(i == self.mode.currentIndex())
            radio.clicked.connect(lambda checked=False, index=i: self.mode.setCurrentIndex(index))
            self.mode_buttons.append(radio)
            opt.body.addWidget(radio)
        self.mode.currentIndexChanged.connect(lambda i: self.mode_buttons[i].setChecked(True))
        self.duration = spin(o.duration_s, 0.01, 86400, 3, "s")
        self.count = ispin(o.repeat_count, 1, 100000, "files")
        self.interval = spin(o.interval_s, 0, 86400, 2, "s")
        self.pre = spin(o.pre_record_s, 0, 60, 3, "s")
        self.post = spin(o.post_record_s, 0, 60, 3, "s")
        for text, w in (("Manual recording", self.mode), ("Duration per file", self.duration), ("Number of files", self.count),
                        ("Pause between files", self.interval), ("Pre-record", self.pre),
                        ("Post-record (protocols)", self.post)):
            f.addRow(text, w)
            (w.currentIndexChanged if isinstance(w, QComboBox) else w.valueChanged).connect(self._apply)
        f.setRowVisible(self.mode, False)
        opt.body.addLayout(f)
        opt.setToolTip("Timed series saves consecutive files while voltage controls and protocols remain available. "
                                 "Pre-record uses samples already in memory. Pauses between repeated files are "
                                 "software-timed; each file's own range is sample-exact.")
        opt.body.addStretch(1)
        lay.addWidget(opt, 2)
        st = Card("Current recording")
        self.status = label("", "trialStatus", wrap=True)
        st.body.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.hide()
        st.body.addWidget(self.progress)
        st.body.addStretch(1)
        lay.addWidget(st, 2)
        files = Card("Files of this pipette")
        self._file_rows = {}
        self.files = QTableWidget(0, len(self.FILE_HEADERS))
        self.files.setHorizontalHeaderLabels(self.FILE_HEADERS)
        self.files.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.files.setShowGrid(False)
        self.files.setAlternatingRowColors(False)
        self.files.verticalHeader().setDefaultSectionSize(26)
        self.files.verticalHeader().hide()
        self.files.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.files.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.files.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.files.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.files.horizontalHeader().setSectionResizeMode(self.NOTE_COLUMN, QHeaderView.Stretch)
        self.files.cellDoubleClicked.connect(self._activate_cell)
        files.body.addWidget(self.files, 1)
        fb = QHBoxLayout()
        o_b, f_b = QPushButton("Open in Data"), QPushButton("Show folder")
        o_b.clicked.connect(self._open_selected_file)
        f_b.clicked.connect(self._show_folder)
        for b in (o_b, f_b):
            fb.addWidget(b)
        fb.addStretch(1)
        files._hl.addLayout(fb)
        self.edit_note = QPushButton("Edit note…")
        self.edit_note.setEnabled(False)
        self.edit_note.clicked.connect(lambda: self._edit_file_note(self.files.currentRow()))
        self.files.itemSelectionChanged.connect(lambda: self.edit_note.setEnabled(bool(self.files.selectedItems())))
        files.body.addWidget(self.edit_note, 0, Qt.AlignLeft)
        lay.addWidget(files, 3)
        self._apply()
        self.refresh_files()

    def _apply(self, *_):
        o = self.ws.record_options
        o.mode = self.mode.currentData()
        o.duration_s, o.repeat_count, o.interval_s = self.duration.value(), self.count.value(), self.interval.value()
        o.pre_record_s, o.post_record_s = self.pre.value(), self.post.value()
        for field, visible in ((self.duration, o.mode != "continuous"), (self.count, o.mode in ("segmented", "repeated")),
                               (self.interval, o.mode == "repeated")):
            self.mode_form.setRowVisible(field, visible)
        self.duration.setEnabled(o.mode != "continuous")
        self.count.setEnabled(o.mode in ("segmented", "repeated"))
        self.pre.setEnabled(o.mode != "segmented")
        self.interval.setEnabled(o.mode == "repeated")

    def refresh_files(self):
        self._preview_key = None
        self.files_requested.emit()

    def _open_selected_file(self):
        item = self.files.currentItem()
        if item is not None and item.isSelected():
            self._open_row(item.row())

    def _open_row(self, row):
        if row >= 0:
            self.open_file.emit(Path(self.files.item(row, 0).data(Qt.UserRole)))

    def _activate_cell(self, row, column):
        if column == self.NOTE_COLUMN:
            self._edit_file_note(row)
        else:
            self._open_row(row)

    def _edit_file_note(self, row):
        item = self.files.item(row, self.NOTE_COLUMN)
        if item is None:
            return
        target = item.data(Qt.UserRole)
        try:
            draft = self.ws.experiment.file_note(target)
        except OSError as exc:
            QMessageBox.warning(self, "Cannot read acquisition note", str(exc))
            return
        while True:
            draft, accepted = QInputDialog.getText(self, "Acquisition file note", file_label(target.path.name), text=draft)
            if not accepted:
                return
            try:
                self.ws.save_file_note(target, draft)
                return
            except OSError as exc:
                QMessageBox.warning(self, "Note not saved", str(exc))

    def update_file_note(self, event):
        for row in range(self.files.rowCount()):
            item = self.files.item(row, self.NOTE_COLUMN)
            if item is None:
                continue
            target = item.data(Qt.UserRole)
            if (target.experiment, target.pipette, target.path.name) == (
                    event["experiment"], event["pipette"], event["recording"]):
                note = self.ws.experiment.file_note(target)
                item.setText(note)
                item.setToolTip(note)
                summary, _, _, recording = self._file_rows[target.path]
                self._file_rows[target.path] = summary, target, note, recording

    def display_files(self, rows):
        try:
            self._update_file_rows(rows)
        except Exception:
            # A partial edit can leave row indices pointing at the wrong file.
            self._file_rows.clear()
            self.files.setRowCount(0)
            raise

    def _update_file_rows(self, rows):
        active = self.ws.recording.active
        exp = self.ws.experiment
        new = {}
        for row in rows:
            target = NoteTarget(row.path, exp.experiment_id, exp.pipette)
            try:
                note = exp.file_note(target)
            except OSError:
                note = "Unavailable"
            new[row.path] = row, target, note, active is not None and active.path == row.path

        old = self._file_rows
        before, after = list(old), list(new)
        selected = None
        if before != after:
            current = self.files.currentRow()
            if current >= 0 and self.files.selectedItems():
                selected = before[current]
            self._sync_file_paths(before, after)
        for i, (path, entry) in enumerate(new.items()):
            if old.get(path) == entry:
                continue
            row, target, note, recording = entry
            duration = "Recording…" if recording else fmt_duration(row.duration)
            values = (file_label(path.name), note, str(row.trial), duration, f"{row.size/1e6:.1f} MB", row.clock)
            for j, value in enumerate(values):
                if path not in old:
                    item = QTableWidgetItem(value)
                    item.setToolTip(str(path) if j == 0 else value)
                    if j == 0:
                        item.setData(Qt.UserRole, str(path))
                    elif j == self.NOTE_COLUMN:
                        item.setData(Qt.UserRole, target)
                    self.files.setItem(i, j, item)
                else:
                    item = self.files.item(i, j)
                    if item.text() != value:
                        item.setText(value)
                        item.setToolTip(value)
                    if j == self.NOTE_COLUMN and old[path][1] != target:
                        item.setData(Qt.UserRole, target)
        self._file_rows = new
        # Selection callbacks need populated items when a row was moved.
        if selected is not None:
            if selected not in new:
                self.files.clearSelection()
                self.files.setCurrentCell(-1, -1)
            elif selected not in old:
                self.files.selectRow(after.index(selected))

    def _sync_file_paths(self, before, after):
        if self._file_rows.keys().isdisjoint(after):
            self.files.setRowCount(0)
            self.files.setRowCount(len(after))
            self._file_rows.clear()
            return
        # Work backwards so edits don't invalidate the remaining row indices.
        edits = SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
        for op, i, end, j, stop in reversed(edits):
            if op == "equal":
                continue
            for index in range(end - 1, i - 1, -1):
                self.files.removeRow(index)
                self._file_rows.pop(before[index])
            for _ in range(stop - j):
                self.files.insertRow(i)

    def _show_folder(self):
        folder = self.ws.experiment.folder()
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def update_state(self):
        rec = self.ws.recording.active
        last = self.ws.recording.last_session
        self.progress.setVisible(bool(rec and rec.end_sample is not None and rec.start_sample is not None))
        if rec is not None:
            if rec.end_sample is not None and rec.start_sample is not None:
                self.progress.setValue(round(1000 * rec.queued_samples / max(1, rec.end_sample - rec.start_sample)))
            progress = ""
            if rec.series and rec.start_sample is not None:
                index = rec.series.writer_index
                progress = f"File {index + 1} of {rec.series.count} · "
            self.status.setText(f"{progress}Recording {file_label(rec.name)}\nOwner: {rec.owner}   Mode: {rec.mode}\n"
                                f"Duration {fmt_duration(rec.duration())}   {rec.queued_samples:,} samples\n"
                                f"Started {datetime.fromtimestamp(rec.created):%H:%M:%S}   Dropped {self.ws.recording.dropped_samples:,}\n"
                                f"Data integrity: {rec.integrity}")
        else:
            key = (self.ws.trial_type, self.ws.experiment.trial_label, self.ws.experiment.simulated)
            if key != self._preview_key:
                self._next_name = self.ws.next_file_name()
                self._preview_key = key
            previous = f"Last file: {file_label(last.name)} ({last.status}, {last.integrity})\n" if last else ""
            self.status.setText(f"Not recording.\n{previous}Next file: {file_label(self._next_name)}")


# ===========================================================================
class MetadataTab(QWidget):
    saved = Signal()
    custom_requested = Signal()

    def __init__(self, ws, theme, parent=None):
        super().__init__(parent)
        self.ws = ws
        self.fields = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        row = QHBoxLayout()
        row.setSpacing(10)
        for g in ("experiment", "pipette", "electrolyte", "lipid", "peptide"):
            card = Card(GROUP_LABELS[g])
            f = _form()
            f.setRowWrapPolicy(QFormLayout.WrapAllRows)
            f.setVerticalSpacing(2)
            for key, lbl, _inh in METADATA_SCHEMA[g]:
                e = QLineEdit()
                self.fields[(g, key)] = e
                if (g, key) in (("experiment", "id"), ("pipette", "number")):
                    e.setReadOnly(True)
                if g == "pipette" and key == "bare_resistance_mohm":
                    continue
                if g == "pipette" and key == "resistance":
                    resistances = QGridLayout()
                    resistances.setVerticalSpacing(2)
                    bare = self.fields[(g, "bare_resistance_mohm")]
                    for column, (title, field) in enumerate((("Bare R (MΩ)", bare), ("R (MΩ)", e))):
                        caption = QLabel(title)
                        caption.setBuddy(field)
                        field.setAccessibleName(title)
                        resistances.addWidget(caption, 0, column)
                        resistances.addWidget(field, 1, column)
                    f.addRow(resistances)
                else:
                    f.addRow(lbl, e)
            card.body.addLayout(f)
            card.body.addStretch(1)
            row.addWidget(card, 1)
        self.amp_card = Card("Amplifier")
        self.amp_card.setToolTip("Edit these values in Hardware Configuration.")
        self.amp_values = {}
        form = _form()
        form.setVerticalSpacing(2)
        fields = (("model", "Model"), ("alpha", "Gain α"), ("beta", "β"), ("filter_khz", "Filter"),
                  ("command_mv_per_v", "External command"), ("vmon_gain", "Voltage monitor"),
                  ("polarity", "Current polarity"), ("auto_scale", "Auto scale"),
                  ("current_channel", "Current input"), ("vmon_channel", "Voltage input"),
                  ("command_channel", "Command output"), ("output_type", "Output type"))
        for key, title in fields:
            value = QLabel()
            form.addRow(label(title, "muted"), value)
            self.amp_values[key] = value
        self.amp_card.body.addLayout(form)
        self.amp_card.body.addStretch(1)
        row.addWidget(self.amp_card, 1)
        outer.addLayout(row, 1)
        self.actions = QWidget()
        b = QHBoxLayout(self.actions)
        b.setContentsMargins(0, 0, 4, 0)
        self.save_state = label("Saved", "muted")
        b.addWidget(self.save_state)
        for edit in self.fields.values():
            edit.textEdited.connect(lambda _: self.save_state.setText("Unsaved changes"))
        custom = QPushButton("Custom fields…")
        custom.clicked.connect(self.custom_requested)
        save = QPushButton("Save metadata", objectName="primary", clicked=self.save)
        b.addWidget(custom)
        b.addWidget(save)
        self.load()

    def configure_amplifier(self, amp):
        values = {"filter_khz": f"{amp.filter_khz:g} kHz",
                  "command_mv_per_v": f"{amp.command_mv_per_v:g} mV/V",
                  "vmon_gain": f"{amp.vmon_gain:g} ×", "beta": f"{amp.beta:g}", "alpha": f"{amp.alpha:g}",
                  "polarity": "Inverted" if amp.polarity < 0 else "Normal",
                  "auto_scale": "On" if amp.auto_scale else "Off"}
        for key, widget in self.amp_values.items():
            widget.setText(str(values.get(key, getattr(amp, key))) or "—")

    def load(self):
        self.save_state.setText("Saved")
        md = self.ws.experiment.metadata
        for (g, k), e in self.fields.items():
            e.setText(str(md.get(g, {}).get(k, "")))

    def save(self):
        em = self.ws.experiment
        md = em.snapshot()
        for (g, k), e in self.fields.items():
            v = e.text().strip()
            if (g, k) == ("pipette", "number"):
                try:
                    v = int(v)
                except ValueError:
                    v = em.pipette
            if not e.isReadOnly():
                md[g][k] = v
        em.update(md, self.ws.sample_index if self.ws.monitoring else None)
        self.save_state.setText("Saved")
        self.saved.emit()
