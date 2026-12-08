"""Two-column level table shared by the cycling card and its options dialog."""
import math

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialogButtonBox, QFrame, QGridLayout, QHeaderView,
                               QHBoxLayout, QInputDialog, QLabel, QMessageBox, QPushButton, QSizePolicy,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ...protocols.models import cycle_sequence, cycling
from ..theme import icon
from .common import ispin, mini_plot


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
    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.library = panel.ws.library
        self.source_protocol = panel.source_protocol
        self.channel_id = panel.channel_id
        self.end_value = panel.end_value
        self.cycles = ispin(panel.cycles.value(), panel.cycles.minimum(), panel.cycles.maximum())
        self.record = QCheckBox("Record to file")
        self.record.setChecked(panel.record.isChecked())
        theme = panel.theme
        unit = panel.unit
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        heading = QHBoxLayout()
        heading.setContentsMargins(18, 8, 18, 5)
        heading.addWidget(QLabel("Voltage Cycling", objectName="cycleTitle"))
        heading.addStretch()
        self.summary = QLabel(objectName="muted")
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
        self.table.set_levels(panel.table.levels())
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
        self.command_label = QLabel(f"Command\n({unit})" if unit else "Command", objectName="muted")
        overview.addWidget(self.command_label)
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
        self.trial = trial
        self.end = end
        self._show_end_value(self.panel.unit)
        trial.setItemText(0, "Same as session")
        for combo in (trial, end):
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(9)
        fields = QGridLayout()
        fields.setContentsMargins(18, 6, 18, 6)
        fields.setHorizontalSpacing(10)
        fields.setVerticalSpacing(3)
        for col, (text, field) in enumerate((("Cycles", self.cycles), ("Save recordings as", trial), ("After cycle", end))):
            label = QLabel(text, objectName="caption")
            label.setBuddy(field)
            field.setAccessibleName(text)
            fields.addWidget(label, 0, col)
            fields.addWidget(field, 1, col)
            fields.setColumnStretch(col, 0 if col == 0 else 1)
        fields.addWidget(self.record, 1, 3)
        self.layout().addLayout(fields)
        footer = QFrame(objectName="cycleFooter")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(16, 7, 16, 7)
        self.saved = QComboBox()
        self.saved.setAccessibleName("Saved cycling protocols")
        self.saved.setToolTip("Load a saved cycle for editing. Save protocol writes the draft to the library.")
        self.saved.setPlaceholderText("Load protocol…")
        self.saved.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.saved.setMinimumContentsLength(12)
        self.refresh_names()
        self.saved.activated.connect(self.load_protocol)
        actions.addWidget(self.saved, 1)
        save = QPushButton("Save protocol…")
        save.setAutoDefault(False)
        save.clicked.connect(self.save_protocol)
        actions.addWidget(save)
        actions.addSpacing(8)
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

    def refresh_names(self):
        self.saved.clear()
        self.saved.addItems(self.library.names(kind="cycle"))
        self.saved.setCurrentIndex(self.saved.findText(self.source_protocol.name) if self.source_protocol else -1)

    def _show_end_value(self, unit):
        i = self.end.findData("defined")
        self.end.setItemText(i, f"Return to {self.end_value:g} {unit}".strip() + " (defined)")

    def load_protocol(self, index):
        name = self.saved.itemText(index)
        try:
            protocol = self.library.load(name)
            if protocol.name != name:
                raise ValueError("This protocol is no longer in the library.")
            levels, cycles = cycle_sequence(protocol)
            if cycles > self.cycles.maximum():
                raise ValueError(f"This editor supports at most {self.cycles.maximum()} cycles.")
            if self.panel.channel.findData(protocol.output_channel) < 0:
                raise ValueError(f"Output channel '{protocol.output_channel}' is unavailable in this hardware profile.")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.refresh_names()
            QMessageBox.warning(self, "Load cycling protocol", str(exc))
            return
        self.source_protocol = protocol
        self.channel_id = protocol.output_channel
        unit = self.panel.ws.profile.channel(self.channel_id).unit
        self.command_label.setText(f"Command\n({unit})" if unit else "Command")
        self.table.horizontalHeaderItem(0).setText(f"Level ({unit})" if unit else "Level")
        self.end_value = protocol.end_value
        self._show_end_value(unit)
        self.end.setCurrentIndex(self.end.findData(protocol.end_behavior))
        self.cycles.setValue(cycles)
        self.record.setChecked(protocol.record)
        if self.trial.findData(protocol.trial_type) < 0:
            self.trial.addItem(protocol.trial_type, protocol.trial_type)
        self.trial.setCurrentIndex(self.trial.findData(protocol.trial_type))
        self.table.set_levels(levels)
        self.table.setCurrentCell(0, 0)
        self.table.scrollToTop()
        self.error.hide()

    def save_protocol(self):
        if not self.valid():
            return
        name, ok = QInputDialog.getText(self, "Save cycling protocol", "Protocol name",
                                        text=self.source_protocol.name if self.source_protocol else "")
        name = name.strip()
        if not ok or not name:
            return
        protocol = cycling(self.channel_id, self.table.numeric_levels(), self.cycles.value(),
                           record=self.record.isChecked(), trial_type=self.trial.currentData() or "",
                           end_behavior=self.end.currentData(), end_value=self.end_value)
        protocol.name = name
        try:
            replace = self.library.exists(name)
            if replace:
                old = self.library.load(name)
                if old.kind != "cycle":
                    raise ValueError("Another kind of protocol already uses this name. Choose a different name.")
                if QMessageBox.question(self, "Replace cycling protocol", f"Replace the saved protocol '{name}'?",
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
                protocol.id, protocol.favorite, protocol.notes = old.id, old.favorite, old.notes
            self.library.save(protocol, overwrite=replace)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            QMessageBox.warning(self, "Save cycling protocol", str(exc))
            return
        self.source_protocol = protocol
        self.refresh_names()
        self.panel.stored.emit(name)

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
