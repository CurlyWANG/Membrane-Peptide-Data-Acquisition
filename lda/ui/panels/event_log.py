"""Event Log card: time (s, acquisition time base), coloured event type, description."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QLineEdit, QMenu,
                               QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from ...storage.file_manager import EVENT_TYPES
from ...storage.file_notes import ACQUISITION_NOTE
from ..theme import icon
from ..widgets.common import Card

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
        self.table = QTableWidget(0, 3, objectName="plain")
        self.table.setHorizontalHeaderLabels(["Time (s)", "Event", "Description"])
        h = self.table.horizontalHeader()
        h.hide()
        self.table.setShowGrid(False)
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.Stretch)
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
        kind = QComboBox()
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
        self.table.scrollToBottom()
