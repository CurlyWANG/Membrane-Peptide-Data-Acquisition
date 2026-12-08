"""Two-column level table shared by the cycling card and its options dialog."""
import math

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QDialogButtonBox, QFrame, QGridLayout, QHeaderView,
                               QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..theme import icon
from .common import mini_plot


class CycleLevelsTable(QTableWidget):
    levelsChanged = Signal()

    def __init__(self, unit=""):
        super().__init__(0, 2)
        self.setHorizontalHeaderLabels([f"Level ({unit})" if unit else "Level", "Duration (s)"])
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.verticalHeader().setDefaultSectionSize(22)
        self.itemChanged.connect(lambda *_: self.levelsChanged.emit())
        self.model().rowsRemoved.connect(lambda *_: self.levelsChanged.emit())

    def levels(self):
        return [[self.item(row, col).text() for col in range(2)] for row in range(self.rowCount())]

    def set_levels(self, levels):
        with QSignalBlocker(self):
            self.setRowCount(len(levels))
            for row, pair in enumerate(levels):
                self.write_row(row, pair)
        self.levelsChanged.emit()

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
        self.levelsChanged.emit()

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
    def __init__(self, levels, unit, channel_name, theme):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        heading = QHBoxLayout()
        heading.setContentsMargins(18, 8, 18, 5)
        heading.addWidget(QLabel("Voltage Cycling", objectName="cycleTitle"))
        heading.addStretch()
        self.summary = QLabel(channel_name, objectName="muted")
        heading.addWidget(self.summary)
        layout.addLayout(heading)

        self.table = CycleLevelsTable(unit)
        self.table.setObjectName("cycleSequence")
        self.table.setAccessibleName("Level sequence")
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(21)
        self.table.verticalHeader().setMinimumWidth(40)
        self.table.verticalHeader().setDefaultAlignment(Qt.AlignCenter)
        for col in range(2):
            self.table.horizontalHeaderItem(col).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.table.set_levels(levels)
        sheet = QFrame(objectName="cycleSheet")
        sheet_layout = QVBoxLayout(sheet)
        sheet_layout.setContentsMargins(1, 1, 1, 1)
        sheet_layout.setSpacing(0)
        workspace = QVBoxLayout()
        workspace.setContentsMargins(16, 3, 16, 0)
        workspace.addWidget(sheet)
        layout.addLayout(workspace, 1)
        actions = QHBoxLayout()
        actions.setContentsMargins(12, 4, 6, 4)
        actions.setSpacing(4)
        count = QLabel(objectName="cardTitle")

        def update_count():
            n = self.table.rowCount()
            count.setText(f"{n} level" if n == 1 else f"{n} levels")

        self.table.levelsChanged.connect(update_count)
        update_count()
        actions.addWidget(count)
        actions.addStretch()
        add = QPushButton("Add level")
        add.setIcon(icon("plus", theme["muted"]))
        add.clicked.connect(self.table.add_level)
        remove = QPushButton("Remove level")
        remove.setIcon(icon("minus", theme["muted"]))
        remove.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()))
        remove.setEnabled(False)
        self.table.currentCellChanged.connect(lambda row, *_: remove.setEnabled(row >= 0))
        paste = QPushButton("Paste levels")
        paste.setIcon(icon("paste", theme["muted"]))
        paste.setToolTip("Paste two spreadsheet columns (level, duration in seconds) over rows "
                         "starting at the selected row. Extra rows are appended.")
        paste.clicked.connect(self.paste_levels)
        shortcut = QShortcut(QKeySequence.StandardKey.Paste, self.table)
        shortcut.setContext(Qt.WidgetShortcut)
        shortcut.activated.connect(self.paste_levels)
        for button in (add, remove, paste):
            button.setAutoDefault(False)
            button.setObjectName("cycleTool")
            button.setIconSize(QSize(14, 14))
            actions.addWidget(button)
        sheet_layout.addLayout(actions)
        sheet_layout.addWidget(self.table, 1)
        self.error = QLabel(objectName="errorText")
        self.error.setContentsMargins(10, 3, 10, 3)
        self.error.setWordWrap(True)
        self.error.hide()
        sheet_layout.addWidget(self.error)
        self.table.itemChanged.connect(self.error.hide)

        overview = QHBoxLayout()
        overview.setContentsMargins(18, 6, 18, 0)
        overview.addWidget(QLabel(f"Command\n({unit})" if unit else "Command", objectName="muted"))
        self.plot = mini_plot(theme, width=None, height=72)
        self.plot.setToolTip("Command waveform for one cycle")
        self.plot.setAccessibleName("Command waveform for one cycle")
        self.plot.showAxis("bottom")
        self.plot.getPlotItem().layout.setContentsMargins(1, 2, 8, 0)
        bottom = self.plot.getAxis("bottom")
        bottom.setHeight(16)
        bottom.setTickFont(self.plot.getAxis("left").style["tickFont"])
        bottom.setTextPen(theme["plot_fg"])
        for axis in ("bottom", "left"):
            self.plot.getAxis(axis).setStyle(tickLength=0, tickTextOffset=4)
            self.plot.getAxis(axis).setPen(theme["border"])
        self.plot.getAxis("left").setWidth(42)
        policy = self.plot.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.plot.setSizePolicy(policy)
        overview.addWidget(self.plot, 1)
        layout.addLayout(overview)

    def add_settings(self, trial, end, buttons, save_default):
        fields = QGridLayout()
        fields.setContentsMargins(18, 6, 18, 6)
        fields.setHorizontalSpacing(14)
        fields.setVerticalSpacing(3)
        for col, (text, combo) in enumerate((("Save recordings as", trial), ("After cycle", end))):
            label = QLabel(text, objectName="caption")
            label.setBuddy(combo)
            combo.setAccessibleName(text)
            fields.addWidget(label, 0, col)
            fields.addWidget(combo, 1, col)
            fields.setColumnStretch(col, 1)
        self.layout().addLayout(fields)
        footer = QFrame(objectName="cycleFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(16, 7, 16, 7)
        save_default.setAutoDefault(False)
        save_default.setObjectName("cycleSecondary")
        actions.addWidget(save_default)
        actions.addStretch()
        ok = buttons.button(QDialogButtonBox.Ok)
        ok.setObjectName("primary")
        ok.setDefault(True)
        for button in buttons.buttons():
            button.setMinimumWidth(72)
        actions.addWidget(buttons)
        self.layout().addWidget(footer)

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
