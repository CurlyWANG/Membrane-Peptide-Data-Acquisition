"""Two-column level table shared by the cycling card and its options dialog."""
import math

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QHeaderView, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)


class CycleLevelsTable(QTableWidget):
    def __init__(self, unit=""):
        super().__init__(0, 2)
        self.setHorizontalHeaderLabels([f"Level ({unit})" if unit else "Level", "Duration (s)"])
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.verticalHeader().setDefaultSectionSize(22)

    def levels(self):
        return [[self.item(row, col).text() for col in range(2)] for row in range(self.rowCount())]

    def set_levels(self, levels):
        with QSignalBlocker(self):
            self.setRowCount(len(levels))
            for row, pair in enumerate(levels):
                self.write_row(row, pair)

    def write_row(self, row, pair):
        for col, value in enumerate(pair):
            item = QTableWidgetItem(str(value))
            item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.setItem(row, col, item)

    def add_level(self):
        row = self.rowCount()
        with QSignalBlocker(self):
            self.insertRow(row)
            self.write_row(row, ("0", "1"))
        self.setCurrentCell(row, 0)
        self.scrollToItem(self.currentItem())
        self.setFocus()

    def numeric_levels(self):
        if not self.rowCount():
            raise ValueError("Add at least one level.")
        levels = []
        for row, pair in enumerate(self.levels(), 1):
            try:
                level, duration = map(float, pair)
            except ValueError:
                raise ValueError(f"Row {row}: enter numbers for level and duration.") from None
            if not math.isfinite(level) or not math.isfinite(duration) or duration < 0:
                raise ValueError(f"Row {row}: enter a finite level and a finite duration of 0 s or more.")
            levels.append((level, duration))
        return levels


class CycleLevelsEditor(QWidget):
    def __init__(self, levels, unit):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = CycleLevelsTable(unit)
        self.table.set_levels(levels)
        layout.addWidget(self.table, 1)
        actions = QHBoxLayout()
        add = QPushButton("Add level")
        add.clicked.connect(self.table.add_level)
        remove = QPushButton("Remove level")
        remove.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()))
        paste = QPushButton("Paste levels")
        paste.setToolTip("Paste two spreadsheet columns (level, duration in seconds) over rows "
                         "starting at the selected row. Extra rows are appended.")
        paste.clicked.connect(self.paste_levels)
        shortcut = QShortcut(QKeySequence.StandardKey.Paste, self.table)
        shortcut.setContext(Qt.WidgetShortcut)
        shortcut.activated.connect(self.paste_levels)
        for button in (add, remove, paste):
            button.setAutoDefault(False)
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        self.error = QLabel(objectName="errorText")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        self.table.itemChanged.connect(self.error.hide)

    def paste_levels(self):
        rows = [line.split("\t") for line in QApplication.clipboard().text().splitlines()]
        if not rows or any(len(row) != 2 for row in rows):
            self.error.setText("Copy two columns: level and duration in seconds.")
            self.error.show()
            return
        start = max(0, self.table.currentRow())
        levels = self.table.levels()
        levels[start:start + len(rows)] = rows
        self.table.set_levels(levels)
        self.table.setCurrentCell(start, 0)
        self.error.hide()

    def valid(self):
        self.table.setFocus()  # Commit the active cell before OK or Set as default reads it.
        try:
            self.table.numeric_levels()
        except ValueError as exc:
            self.error.setText(str(exc))
            self.error.show()
            return False
        return True
