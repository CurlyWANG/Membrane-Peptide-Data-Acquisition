"""Data page file list: recordings grouped by pipette, searchable, stable across refreshes.

The path is the identity of a row. Rebuilding or filtering the list never reports a selection:
`file_selected` is emitted only when the operator moves to another file.
"""
from collections import Counter
from dataclasses import replace

from PySide6.QtCore import QPoint, QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate

from ...storage.recording_paths import pipette_number
from ..widgets.common import file_label, fmt_duration
from .recording_files import CONDITION_GROUPS, with_note_event

PATH = Qt.UserRole
EMPTY_CONDITION = {"peptide": "No peptide", "lipid": "Lipid not entered", "electrolyte": "Buffer not entered"}
NO_FILES, NO_MATCH = "No recordings in this experiment yet", "No files match"


def short_duration(seconds):
    if seconds is None:
        return ""
    return f"{seconds:.1f} s" if seconds < 60 else fmt_duration(seconds)


def recording_title(row):
    """Trial and label as the operator named them; the file name when the file carries neither."""
    parts = [str(part) for part in (row.trial, row.label) if part]
    return " · ".join(parts) if parts else file_label(row.path.name)


def fault_text(row):
    """'incomplete: DAQ fault' for a file that needs a second look, or ''."""
    fault = getattr(row, "fault", "")
    detail = getattr(row, "error", "") or getattr(row, "issues", "") or getattr(row, "short", "")
    return f"{fault}: {detail}" if fault and detail else fault


def group_conditions(rows):
    """{group: Counter of texts} over the files that carry metadata. An empty text counts as its own value."""
    known = [row.conditions for row in rows if getattr(row, "conditions", None)]
    return {group: Counter(c.get(group) or EMPTY_CONDITION[group] for c in known) for group in CONDITION_GROUPS} \
        if known else {}


def condition_label(group, values, spelled_out):
    """The one text of a group. Of several, two can be spelled out; more are counted."""
    if len(values) > 1:
        return " / ".join(values) if spelled_out and len(values) == 2 else f"Multiple ({len(values)})"
    text = next(iter(values), "")
    return "" if text == EMPTY_CONDITION[group] and group != "peptide" else text


def file_count(count):
    return f"{count} file" if count == 1 else f"{count} files"


class DataBrowser(QListWidget):
    file_selected = Signal(object)

    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self.setObjectName("fileList")
        self.setAccessibleName("Experiment files grouped by pipette")
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setItemDelegate(_Delegate(theme, self))
        self.theme = theme
        self.root = None
        self.rows = {}              # path text -> summary
        self.resistance = {}        # path text -> cell with text, method and reason
        self.collapsed = set()      # (experiment folder, pipette), remembered for this run
        self.recording = None
        self.query = ""
        self.loaded = False
        self.currentItemChanged.connect(lambda item, _: self._report(item))
        self.itemClicked.connect(self._report)
        self.itemActivated.connect(self._report)

    def _report(self, item):
        if item is not None and item.data(PATH):
            self.file_selected.emit(self.rows[item.data(PATH)].path)

    # ---- content ---------------------------------------------------------
    def show_files(self, root, groups, current=None, recording=None):
        """groups: [(folder, rows newest first)]. Keeps the selection, the scroll position and collapsed groups."""
        same_root = root == self.root
        before = self.currentItem().data(PATH) if self.currentItem() else None
        anchor = self._anchor() if same_root else None
        self.root, self.recording, self.loaded = root, recording, True
        with QSignalBlocker(self):
            self.clear()
            self.rows = {}
            number = lambda folder: -1 if pipette_number(folder) is None else pipette_number(folder)
            ordered = sorted(((folder, rows) for folder, rows in groups if rows), key=lambda pair: pair[0].name)
            ordered.sort(key=lambda pair: (number(pair[0]), max(getattr(row, "modified", 0) for row in pair[1])),
                         reverse=True)
            for folder, rows in ordered:
                self._add_group(folder, rows)
            self.apply_filter()
            self.select(current)
            self.doItemsLayout()
            if anchor:
                self._restore(anchor)
            elif self.currentItem() and not (same_root and self.currentItem().data(PATH) == before):
                self.scrollToItem(self.currentItem())
            else:
                self.scrollToTop()          # selecting the row again has scrolled to it
        self.viewport().update()

    def _add_group(self, folder, rows):
        number = pipette_number(folder)
        header = QListWidgetItem()
        header.setFlags(Qt.ItemIsEnabled)
        header.group = str(folder.parent), folder.name if number is None else number
        name = folder.name.split("__")[0] if number is None else f"P{number:02d}"
        values = group_conditions(rows)
        one_differs = sum(len(counter) > 1 for counter in values.values()) == 1

        def lines(spelled_out):
            labels = {group: condition_label(group, values[group], spelled_out) for group in values}
            return (" ".join(filter(None, (name, labels.get("peptide")))),
                    " · ".join(filter(None, (labels.get("lipid"), labels.get("electrolyte")))))
        header.title, header.detail = lines(one_differs)
        header.short_title, header.short_detail = lines(False)      # drawn where the full line does not fit
        header.count = len(rows)
        header.conditions = " ".join(text for counter in values.values() for text in counter)
        header.setText(" · ".join(filter(None, (header.title, header.detail, file_count(len(rows))))))
        tip = [str(folder)]
        for group, counter in values.items():
            tip += [f"{group.capitalize()}: " + ", ".join(
                f"{text} ({file_count(count)})" if len(counter) > 1 else text for text, count in counter.items())]
        if self.recording and any(getattr(row, "trial", "") == "IV" for row in rows):
            tip.append("Resistance is filled in after recording stops")
        header.setToolTip("\n".join(tip))
        self.addItem(header)
        for row in rows:
            key = str(row.path)
            self.rows[key] = row
            item = QListWidgetItem()
            item.setData(PATH, key)
            item.header = header
            self.addItem(item)
            self._describe(item)

    def _describe(self, item):
        row = self.rows[item.data(PATH)]
        cell = self.resistance.get(item.data(PATH))
        state = "recording" if row.path == self.recording else fault_text(row)
        parts = [recording_title(row), getattr(row, "note", ""), cell.text if cell else "", state,
                 short_duration(row.duration), row.clock]
        item.setText(f"{file_label(row.path.name)}\n" + " · ".join(part for part in parts if part))
        tip = [str(row.path), f"{row.size / 1e6:.1f} MB"]
        if state:
            tip.append("Still recording" if state == "recording" else
                       ": ".join(filter(None, (f"▲ {row.fault}", row.details))))
        if getattr(row, "note", ""):
            tip.append(f"Note: {row.note}")
        if cell:
            tip.append(f"Resistance {cell.text} · {cell.method or cell.reason}")
        elif getattr(row, "trial", "") == "IV" and state and state != "recording":
            tip.append("Resistance: not computed for incomplete files")
        item.setToolTip("\n".join(tip))
        item.search = f"{item.text()} {' '.join(getattr(row, 'conditions', {}).values())}".casefold()

    def item_for(self, path):
        key = str(path)
        return next((item for item in map(self.item, range(self.count())) if item.data(PATH) == key), None)

    def set_note(self, path, text):
        key = str(path)
        if key in self.rows and self.rows[key].note != text:
            self.rows[key] = replace(self.rows[key], note=text)
            self._changed(key)

    def update_file_note(self, event):
        for row in list(self.rows.values()):
            if (changed := with_note_event(row, event)) is not row:
                self.set_note(row.path, changed.note)

    def set_resistance(self, path, cell):
        self.resistance[str(path)] = cell
        self._changed(str(path))

    def _changed(self, key):
        if item := self.item_for(key):
            with QSignalBlocker(self):
                self._describe(item)
                self.apply_filter()
            self.viewport().update()

    def shown_folders(self):
        """Pipette folders with a file in view."""
        view = self.viewport().rect()
        return {self.rows[item.data(PATH)].path.parent for item in map(self.item, range(self.count()))
                if item.data(PATH) and not item.isHidden() and self.visualItemRect(item).intersects(view)}

    # ---- selection -------------------------------------------------------
    def select(self, path):
        """Show path as the current row without reporting a selection. Returns whether it is listed."""
        item = self.item_for(path) if path else None
        with QSignalBlocker(self):
            if item is None:
                self.setCurrentRow(-1)
                self.clearSelection()
            else:
                self.setCurrentItem(item)
        self.viewport().update()
        return item is not None

    def reveal(self, path):
        """Select path, opening its group when it is collapsed."""
        if not self.select(path):
            return False
        group = self.currentItem().header.group
        if group in self.collapsed:
            self.collapsed.discard(group)
            self.apply_filter()
        self.scrollToItem(self.currentItem())
        return True

    def _step(self, count):
        """Move count visible files down (negative: up), also from a row hidden by a search or a collapsed group."""
        files = [i for i in range(self.count()) if self.item(i).data(PATH) and not self.item(i).isHidden()]
        if not files:
            return
        current = self.currentRow()
        if count > 0:
            after = [i for i in files if i > current]
            target = after[min(count, len(after)) - 1] if after else None
        else:
            before = [i for i in files if i < current] if current >= 0 else files
            target = before[max(count, -len(before))] if before else None
        if target is not None:
            self.setCurrentRow(target)
            self.scrollToItem(self.item(target))

    def keyPressEvent(self, event):
        page = max(1, self.viewport().height() // _Delegate.ROW - 1)
        steps = {Qt.Key_Down: 1, Qt.Key_Up: -1, Qt.Key_PageDown: page, Qt.Key_PageUp: -page,
                 Qt.Key_End: self.count(), Qt.Key_Home: -self.count()}
        if event.key() in steps and event.modifiers() in (Qt.NoModifier, Qt.KeypadModifier):
            if self.count():
                self._step(steps[event.key()])
            event.accept()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if item is not None and not item.data(PATH):
            if event.button() == Qt.LeftButton:
                self.toggle(item)
            event.accept()
            return
        super().mousePressEvent(event)

    def toggle(self, header):
        self.collapsed ^= {header.group}
        self.apply_filter()

    # ---- filter ----------------------------------------------------------
    def set_filter(self, text):
        self.query = text
        self.apply_filter()

    def apply_filter(self):
        """Hide rows only. A collapsed group opens while searching, so its matches are not missed."""
        # A pasted full file name finds its row; ".tdms" alone finds none.
        words = [(file_label(word) or word).casefold() for word in self.query.split()]
        header, matches = None, 0
        with QSignalBlocker(self):
            for item in map(self.item, range(self.count())):
                if not item.data(PATH):
                    if header:
                        header.setHidden(not matches)
                    header, matches = item, 0
                    item.closed = item.group in self.collapsed and not words
                    continue
                found = all(word in item.search or word in header.title.casefold() for word in words)
                item.setHidden(not found or header.closed)
                matches += found
            if header:
                header.setHidden(not matches)
        self.viewport().update()

    @property
    def message(self):
        if not self.loaded or any(not self.item(i).isHidden() for i in range(self.count())):
            return ""
        return NO_MATCH if self.rows else NO_FILES

    # ---- scroll position -------------------------------------------------
    def _key(self, item):
        return item.data(PATH) or item.group

    def _anchor(self):
        """The first visible row and its offset; None at the top, where new files should come into view."""
        item = self.itemAt(QPoint(5, 1))
        if item is None or not self.verticalScrollBar().value():
            return None
        return self._key(item), self.visualItemRect(item).top(), self.verticalScrollBar().value()

    def _restore(self, anchor):
        key, top, value = anchor
        bar = self.verticalScrollBar()
        self.updateGeometries()
        bar.setValue(value)
        item = next((item for item in map(self.item, range(self.count())) if self._key(item) == key), None)
        if item is not None and not item.isHidden():
            bar.setValue(bar.value() + self.visualItemRect(item).top() - top)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.message:
            painter = QPainter(self.viewport())
            painter.setPen(QColor(self.theme["muted"]))
            painter.drawText(self.viewport().rect().adjusted(10, 16, -10, 0),
                             Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, self.message)


class _Delegate(QStyledItemDelegate):
    ROW = 40

    def __init__(self, theme, view):
        super().__init__(view)
        self.theme, self.view = theme, view

    def sizeHint(self, option, index):
        item = self.view.itemFromIndex(index)
        tall = index.data(PATH) or getattr(item, "detail", "")
        return QSize(120, self.ROW if tall else 28)

    def paint(self, p, option, index):
        item = self.view.itemFromIndex(index)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        small = QFont(option.font)
        if small.pointSizeF() > 0:
            small.setPointSizeF(small.pointSizeF() * .88)
        bold = QFont(option.font)
        bold.setBold(True)
        if index.data(PATH):
            self._file(p, option, item, small, bold)
        else:
            self._header(p, option.rect, item, small, bold)
        p.restore()

    def _text(self, p, font, color, box, text, align=Qt.AlignLeft):
        """Draw elided text and return its width."""
        if box.width() <= 0 or not text:
            return 0
        p.setFont(font)
        p.setPen(QColor(self.theme[color]))
        shown = p.fontMetrics().elidedText(text, Qt.ElideRight, box.width())
        p.drawText(box, align | Qt.AlignVCenter, shown)
        return p.fontMetrics().horizontalAdvance(shown)

    @staticmethod
    def _fitting(font, box, text, short):
        return text if QFontMetrics(font).horizontalAdvance(text) <= box.width() else short

    def _header(self, p, r, item, small, bold):
        p.fillRect(r, QColor(self.theme["surface_alt"]))
        first = QRect(r.x() + 8, r.y() + (3 if item.detail else 0), r.width() - 18, 18 if item.detail else r.height())
        used = self._text(p, small, "muted", first, str(item.count), Qt.AlignRight)
        self._text(p, small, "muted", first, "▸" if getattr(item, "closed", False) else "▾")
        box = first.adjusted(14, 0, -used - 8, 0)
        self._text(p, bold, "text", box, self._fitting(bold, box, item.title, item.short_title))
        if item.detail:
            box = QRect(first.x() + 14, r.y() + 20, first.width() - 14, 16)
            self._text(p, small, "muted", box, self._fitting(small, box, item.detail, item.short_detail))

    def _file(self, p, option, item, small, bold):
        r, row = option.rect, self.view.rows[item.data(PATH)]
        selected = bool(option.state & QStyle.State_Selected)
        if selected or option.state & QStyle.State_MouseOver:
            box = r.adjusted(2, 1, -2, -1)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(self.theme["accent_soft" if selected else "surface_alt"]))
            p.drawRoundedRect(box, 4, 4)
            if selected:
                p.setBrush(QColor(self.theme["accent"]))
                p.drawRect(box.x(), box.y(), 3, box.height())
        first = QRect(r.x() + 12, r.y() + 3, r.width() - 22, 18)
        second = QRect(first.x(), r.y() + 21, first.width(), 16)
        # The right-hand column comes first, so a long name or note never pushes it out.
        cell = self.view.resistance.get(item.data(PATH))
        fault = getattr(row, "fault", "")
        if row.path == self.view.recording:
            used = self._text(p, bold, "rec", first, "● recording", Qt.AlignRight)
        elif fault:
            used = self._text(p, bold, "rec", first, f"▲ {fault}", Qt.AlignRight)
        elif cell:
            used = 0
            if cell.estimate:           # told apart from a linear fit without hovering
                used = self._text(p, small, "muted", first, "est.", Qt.AlignRight) + 4
            used += self._text(p, bold, "trace_i" if cell.method else "muted", first.adjusted(0, 0, -used, 0),
                               cell.text, Qt.AlignRight)
        else:
            used = 0
        sequence = row.path.stem.split("-", 1)[0]
        name = first.adjusted(0, 0, -used - 8 if used else 0, 0)
        if sequence.isdecimal():
            name.adjust(self._text(p, small, "muted", name, sequence) + 6, 0, 0, 0)
        if getattr(row, "simulated", False):
            name.adjust(self._text(p, small, "sim", name, "SIM") + 6, 0, 0, 0)
        self._text(p, bold, "text", name, recording_title(row))
        used = self._text(p, small, "muted", second, " · ".join(filter(None, (row.clock, short_duration(row.duration)))),
                          Qt.AlignRight)
        if note := getattr(row, "note", ""):
            self._text(p, small, "accent", second.adjusted(18, 0, -used - 8, 0), f"✎ {note}")
