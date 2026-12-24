"""Two-column level table shared by the cycling card and its options dialog."""
import math

from PySide6.QtCore import QPoint, QPointF, QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QAbstractItemDelegate, QAbstractItemView, QApplication, QCheckBox, QComboBox,
                               QDialogButtonBox, QFrame, QGridLayout, QHeaderView, QHBoxLayout, QInputDialog, QLabel,
                               QMessageBox, QPushButton, QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout,
                               QWidget)

from ...protocols.models import cycle_sequence, cycling
from ..theme import icon
from .common import draw_grip, ispin, mini_plot
from .cycle_saved import SavedCycleList, confirm, file_problem

# Fields that decide whether the editor still matches the protocol it was loaded from
# (the same ones CyclePanel.build compares).
SOURCE_FIELDS = ("segments", "output_channel", "record", "trial_type", "end_behavior", "end_value")


class LevelGripHeader(QHeaderView):
    """Row-number header that doubles as the drag handle of the level table.

    Mouse handling is our own instead of Qt's row drag-and-drop, which can drop a row's
    items onto the target row instead of inserting it. A drag only ever calls
    CycleLevelsTable.move_level once, on release.
    """

    def __init__(self, table, theme):
        super().__init__(Qt.Vertical, table)
        self.table, self.theme = table, theme
        self.setSectionsClickable(True)
        self.setHighlightSections(False)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("Drag to reorder")
        self.press = None       # (row, y) of the mouse press on a section
        self.drag_row = None    # row being dragged, once the mouse has moved far enough
        self.gap = None         # drop position 0..rowCount: insert before this row
        self.overlay = _DropOverlay(table, self)

    def paintSection(self, painter, rect, index):
        painter.save()
        super().paintSection(painter, rect, index)
        painter.restore()
        draw_grip(painter, rect.left() + 7, rect.center().y() + 0.5,
                  self.theme["muted" if self.count() > 1 else "faint"])

    def gap_at(self, y):
        """Drop position for a y in header coordinates (same vertical axis as the viewport)."""
        if y < 0:
            return 0
        row = self.logicalIndexAt(y)
        if row < 0:
            return self.count()
        return row if y < self.sectionViewportPosition(row) + self.sectionSize(row) / 2 else row + 1

    def mousePressEvent(self, event):
        row = self.logicalIndexAt(event.position().toPoint())
        if event.button() == Qt.LeftButton and row >= 0 and self.count() > 1:
            self.press = (row, event.position().y())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        y = event.position().y()
        if self.drag_row is None:
            if self.press is None or abs(y - self.press[1]) < QApplication.startDragDistance():
                return super().mouseMoveEvent(event) if self.press is None else None
            self.table.commit_edit()
            # The header takes no focus; give it to the table so Esc cancels this drag
            # instead of reaching the dialog and closing the window.
            self.table.setFocus(Qt.MouseFocusReason)
            self.drag_row = self.press[0]
            self.setCursor(Qt.ClosedHandCursor)
        bar = self.table.verticalScrollBar()
        if y < 8:
            bar.setValue(bar.value() - 1)
        elif y > self.height() - 8:
            bar.setValue(bar.value() + 1)
        self.gap = self.gap_at(y)
        self.overlay.refresh()

    def mouseReleaseEvent(self, event):
        drag, gap = self.drag_row, self.gap
        self.cancel_drag()
        if drag is None:
            return super().mouseReleaseEvent(event)
        if gap is not None:
            self.table.move_level(drag, gap if gap <= drag else gap - 1)

    def cancel_drag(self):
        self.press = self.drag_row = self.gap = None
        self.setCursor(Qt.OpenHandCursor)
        self.overlay.refresh()


class _DropOverlay(QWidget):
    """Paints the dragged row's outline and the blue drop line above the level table."""

    def __init__(self, table, header):
        super().__init__(table)
        self.table, self.header = table, header
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()

    def refresh(self):
        active = self.header.drag_row is not None
        self.setVisible(active)
        if active:
            self.setGeometry(self.table.rect())
            self.raise_()
            self.update()

    def paintEvent(self, _event):
        header, theme = self.header, self.header.theme
        row, gap = header.drag_row, header.gap
        if row is None:
            return
        top = header.geometry().top()
        left, right = header.geometry().left(), self.table.viewport().geometry().right()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        y = top + header.sectionViewportPosition(row)
        p.fillRect(QRect(left, y, right - left, header.sectionSize(row)), QColor(255, 255, 255, 140))
        p.setPen(QPen(QColor(theme["border_strong"]), 1, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRect(left + 1, y, right - left - 2, header.sectionSize(row) - 1))
        if gap is not None:
            if gap < header.count():
                line = header.sectionViewportPosition(gap)
            else:
                line = header.sectionViewportPosition(gap - 1) + header.sectionSize(gap - 1)
            line = min(max(top + line, top + 1), self.table.viewport().geometry().bottom())
            accent = QColor(theme["accent"])
            p.setPen(QPen(accent, 2))
            p.drawLine(QPoint(left + 8, line), QPoint(right, line))
            p.setBrush(QColor(theme["surface"]))
            p.drawEllipse(QPointF(left + 4, line), 3, 3)
        p.end()


class CycleLevelsTable(QTableWidget):
    levelsChanged = Signal()

    def __init__(self, unit=""):
        super().__init__(0, 2)
        self.reorderable = False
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

    def enable_reordering(self, theme):
        """Grip header for dragging rows, and Alt+Up / Alt+Down (options window only)."""
        self.reorderable = True
        header = LevelGripHeader(self, theme)
        self.setVerticalHeader(header)
        header.setSectionResizeMode(QHeaderView.Fixed)
        return header

    def commit_edit(self):
        """Write the text being typed into its cell and close the cell editor."""
        if self.state() != QAbstractItemView.EditingState:
            return
        editor = self.indexWidget(self.currentIndex())
        if editor is not None:
            self.commitData(editor)
            self.closeEditor(editor, QAbstractItemDelegate.NoHint)

    def move_level(self, src, dst):
        """Move row src so that it ends up at row dst, keeping both cells' text as typed.

        Returns False (and emits nothing) when the row would stay where it is.
        """
        self.commit_edit()
        n = self.rowCount()
        if not (0 <= src < n and 0 <= dst < n) or src == dst:
            return False
        column = max(0, self.currentColumn())
        levels = self.levels()
        levels.insert(dst, levels.pop(src))
        with QSignalBlocker(self):
            for row in range(min(src, dst), max(src, dst) + 1):
                self.write_row(row, levels[row])
        self.setCurrentCell(dst, column)
        self.scrollToItem(self.currentItem())
        self.levelsChanged.emit()
        return True

    def move_current(self, step):
        row = self.currentRow()
        return row >= 0 and self.move_level(row, row + step)

    def keyPressEvent(self, event):
        key = event.key()
        if self.reorderable and event.modifiers() == Qt.AltModifier and key in (Qt.Key_Up, Qt.Key_Down):
            self.move_current(-1 if key == Qt.Key_Up else 1)
            return
        if key == Qt.Key_Escape and isinstance(self.verticalHeader(), LevelGripHeader) \
                and self.verticalHeader().drag_row is not None:
            self.verticalHeader().cancel_drag()
            return
        super().keyPressEvent(event)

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


def follow_library(source, old, new):
    """The source protocol after the library renamed `old` to `new` (new=None: deleted)."""
    if source is None or source.name != old:
        return source
    if new is None:
        return None
    source = source.copy()
    source.name = new
    return source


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
        heading.addSpacing(10)
        self.source_chip = QLabel(objectName="cycleChip")
        self.source_chip.setToolTip("The saved protocol these levels were loaded from")
        self.source_chip.hide()
        heading.addWidget(self.source_chip)
        heading.addStretch()
        self.summary = QLabel(objectName="muted")
        heading.addWidget(self.summary)
        layout.addLayout(heading)

        self.table = CycleLevelsTable(unit)
        self.table.enable_reordering(theme)
        self.table.setObjectName("cycleSequence")
        self.table.setAccessibleName("Level sequence")
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setDefaultSectionSize(21)
        self.table.verticalHeader().setMinimumWidth(46)
        self.table.verticalHeader().setDefaultAlignment(Qt.AlignRight | Qt.AlignVCenter)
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
        self.move_buttons = []
        for kind, step, tip in (("up", -1, "Move level up (Alt+↑)"), ("down", 1, "Move level down (Alt+↓)")):
            button = QPushButton()
            button.setIcon(icon(kind, theme["muted"]))
            button.setToolTip(tip)
            button.setAccessibleName(tip.split(" (")[0])
            button.clicked.connect(lambda _=False, step=step: self.table.move_current(step))
            self.move_buttons.append(button)
        add = QPushButton("Add level")
        add.setIcon(icon("plus", theme["muted"]))
        add.clicked.connect(self.table.add_level)
        remove = QPushButton("Remove level")
        remove.setIcon(icon("minus", theme["muted"]))
        remove.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()))
        remove.setEnabled(False)
        self.table.currentCellChanged.connect(lambda row, *_: remove.setEnabled(row >= 0))

        def update_move_buttons(*_):
            row, n = self.table.currentRow(), self.table.rowCount()
            self.move_buttons[0].setEnabled(row > 0)
            self.move_buttons[1].setEnabled(0 <= row < n - 1)

        self.table.currentCellChanged.connect(update_move_buttons)
        self.table.levelsChanged.connect(update_move_buttons)
        update_move_buttons()
        paste = QPushButton("Paste levels")
        paste.setIcon(icon("paste", theme["muted"]))
        paste.setToolTip("Paste two spreadsheet columns (level, duration in seconds) over rows "
                         "starting at the selected row. Extra rows are appended.")
        paste.clicked.connect(self.paste_levels)
        shortcut = QShortcut(QKeySequence.StandardKey.Paste, self.table)
        shortcut.setContext(Qt.WidgetShortcut)
        shortcut.activated.connect(self.paste_levels)
        for button in (*self.move_buttons, None, add, remove, paste):
            if button is None:
                separator = QFrame(objectName="vsep")
                separator.setFixedSize(1, 16)
                actions.addWidget(separator)
                continue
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
        # The left column replaces the former "Load protocol…" box; CyclePanel places it.
        self.saved = SavedCycleList(self.library, self.panel.theme)
        self.saved.set_loaded(self.source_protocol.name if self.source_protocol else "")
        self.saved.refresh(select=self.source_protocol.name if self.source_protocol else "")
        self.saved.loadRequested.connect(self.request_load)
        self.saved.renamed.connect(self._source_renamed)
        self.saved.deleted.connect(self._source_deleted)
        self.saved.libraryChanged.connect(self.panel.stored.emit)
        for signal in (self.table.levelsChanged, self.cycles.valueChanged, self.record.toggled,
                       trial.currentIndexChanged, end.currentIndexChanged):
            signal.connect(self.update_source_chip)
        self.update_source_chip()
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

    def draft_protocol(self):
        """The editor's values as a cycling protocol (raises ValueError when a cell is invalid)."""
        return cycling(self.channel_id, self.table.numeric_levels(), self.cycles.value(),
                       record=self.record.isChecked(), trial_type=self.trial.currentData() or "",
                       end_behavior=self.end.currentData(), end_value=self.end_value)

    def is_edited(self):
        """True when the editor differs from the saved protocol it was loaded from."""
        if self.source_protocol is None:
            return False
        try:
            draft = self.draft_protocol()
        except (ValueError, OverflowError):
            return True
        return any(getattr(draft, key) != getattr(self.source_protocol, key) for key in SOURCE_FIELDS)

    def has_unsaved_changes(self):
        # A draft that was never saved, or no longer has its source, is kept nowhere else.
        return self.source_protocol is None or self.is_edited()

    def update_source_chip(self, *_):
        chip = self.source_chip
        if self.source_protocol is None:
            chip.hide()
            return
        edited = self.is_edited()
        name = chip.fontMetrics().elidedText(self.source_protocol.name, Qt.ElideRight, 220)
        chip.setText(name + ("  ·  edited" if edited else ""))
        chip.setObjectName("cycleChipEdited" if edited else "cycleChip")
        chip.style().unpolish(chip)
        chip.style().polish(chip)
        chip.show()

    def request_load(self, name):
        """Load a saved protocol, asking first when that would discard unsaved changes."""
        if self.has_unsaved_changes() and not confirm(
                self, "Load cycling protocol",
                f"Load “{name}”? The levels in the editor have unsaved changes. Loading this protocol replaces them.",
                "Load and discard changes"):
            return
        self.load_protocol(name)

    def _source_renamed(self, old, new):
        self.source_protocol = follow_library(self.source_protocol, old, new)
        self.update_source_chip()

    def _source_deleted(self, name):
        # The levels stay in the editor; they simply no longer come from a saved protocol.
        self.source_protocol = follow_library(self.source_protocol, name, None)
        self.update_source_chip()

    def _show_end_value(self, unit):
        i = self.end.findData("defined")
        self.end.setItemText(i, f"Return to {self.end_value:g} {unit}".strip() + " (defined)")

    def load_protocol(self, name):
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
            self.saved.refresh()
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
        self.saved.set_loaded(name)
        self.saved.refresh(select=name)
        self.update_source_chip()

    def save_protocol(self):
        if not self.valid():
            return
        name, ok = QInputDialog.getText(self, "Save cycling protocol", "Protocol name",
                                        text=self.source_protocol.name if self.source_protocol else "")
        name = name.strip()
        if not ok or not name:
            return
        protocol = self.draft_protocol()
        protocol.name = name
        try:
            replace = self.library.exists(name)
            problem = "" if replace else self.library.name_problem(name)
            if problem:
                raise ValueError(problem)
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
            message = file_problem(exc) if isinstance(exc, OSError) else str(exc)
            QMessageBox.warning(self, "Save cycling protocol", message)
            return
        self.source_protocol = protocol
        self.saved.add_saved(name)
        self.update_source_chip()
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
