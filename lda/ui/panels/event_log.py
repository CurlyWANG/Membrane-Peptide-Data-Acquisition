"""Event Log card: time (s, acquisition time base), coloured event type, description."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QLineEdit, QMenu,
                               QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from ...storage.file_manager import EVENT_TYPES
from ...storage.file_notes import ACQUISITION_NOTE
from ..theme import icon
from ..widgets.common import Card, ComboBox

DOT = {"protocol": "#1E9E8F", "output": "#9BBF2A", "record": "#D0342C", "error": "#D0342C", "user": "#1E63B5",
       "image": "#7C3AED", "other": "#8A94A0"}


def _category(kind: str, source: str) -> str:
    k = kind.lower()
    if "error" in k or "problem" in k:
        return "error"
    if k.startswith("protocol"):
        return "protocol"
    if "output" in k or "voltage changed" in k or "amplifier" in k:
        return "output"
    if k.startswith("recording"):
        return "record"
    if "image" in k:
        return "image"
    return "user" if source == "user" else "other"


class EventTable(QTableWidget):
    """Time and Event columns as wide as their widest entry, without measuring every row again.

    Qt's ResizeToContents measures up to 1000 rows for each new entry, which takes longer the
    longer the session, and leaves out the older rows beyond that. Here a new entry only widens
    its columns. All rows are measured when the font or style changes or the list is refilled.
    """
    FITTED = (0, 1)

    def __init__(self, headers: list[str]):
        super().__init__(0, len(headers), objectName="plain")
        self.setHorizontalHeaderLabels(headers)
        h = self.horizontalHeader()
        h.setResizeContentsPrecision(-1)            # every row, when all are measured
        for c in range(len(headers)):
            h.setSectionResizeMode(c, QHeaderView.Fixed if c in self.FITTED else QHeaderView.Stretch)
        self.fit_all()

    def fit_all(self) -> None:
        for c in self.FITTED:
            self.resizeColumnToContents(c)

    def fit_row(self, row: int) -> None:
        for c in self.FITTED:
            width = self.sizeHintForIndex(self.model().index(row, c)).width()
            if width > self.columnWidth(c):
                self.setColumnWidth(c, width)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self.fit_all()


class EventLogPanel(Card):
    def __init__(self, ws, theme, parent=None):
        super().__init__("Event Log", parent, margins=(0, 0, 0, 0))
        self.ws = ws
        self.show_system = True
        add = self.add_tool(icon("plus", theme["text"]), "Add event")
        add.setText("Event")
        add.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        add.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(add)
        for t in EVENT_TYPES:
            m.addAction(t, lambda tt=t: self.ws.add_event(tt))
        add.setMenu(m)
        self.add_tool(icon("pencil", theme["text"]), "Add an event with a description", self._custom)
        flt = self.add_tool(icon("gear", theme["muted"]), "Filter")
        flt.setPopupMode(QToolButton.InstantPopup)
        fm = QMenu(flt)
        a = fm.addAction("Show system events")
        a.setCheckable(True)
        a.setChecked(True)
        a.toggled.connect(self._toggle_system)
        flt.setMenu(fm)
        self.table = EventTable(["Time (s)", "Event", "Description"])
        self.table.horizontalHeader().hide()
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setWordWrap(False)
        self.body.addWidget(self.table)

    def _custom(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Add event")
        f = QFormLayout(dlg)
        kind = ComboBox()
        kind.setEditable(True)
        kind.addItems(EVENT_TYPES)
        desc = QLineEdit()
        f.addRow("Event", kind)
        f.addRow("Description", desc)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        f.addRow(bb)
        if dlg.exec():
            self.ws.add_event(kind.currentText().strip() or "Note", desc.text().strip())

    def _toggle_system(self, on):
        self.show_system = on
        self.table.setRowCount(0)
        self.table.fit_all()
        for ev in self.ws.experiment.events:
            self.append(ev)

    def append(self, ev: dict):
        if not self.show_system and ev.get("source") == "system":
            return
        r = self.table.rowCount()
        self.table.insertRow(r)
        s = ev.get("sample_index")
        t = "" if s is None else f"{s / self.ws.profile.sample_rate:.3f}"
        it0 = QTableWidgetItem(t)
        it0.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        it0.setToolTip(ev.get("wall_time", ""))
        kind = ev.get("type", "")
        it1 = QTableWidgetItem(icon("dot", DOT[_category(kind, ev.get("source", ""))]), kind)
        description = ev.get("description", "")
        if kind == ACQUISITION_NOTE:
            description = f"{ev['recording']} · {description or '(cleared)'}"
        it2 = QTableWidgetItem(description)
        it2.setToolTip(description)
        for c, it in enumerate((it0, it1, it2)):
            self.table.setItem(r, c, it)
        self.table.fit_row(r)
        self.table.scrollToBottom()
