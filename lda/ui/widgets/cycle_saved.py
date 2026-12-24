"""Saved cycling protocols: the left column of the Voltage Cycling options window.

Lists kind=cycle protocols of the protocol library in the user's order (cycle-order.txt) and
manages them in place: load, rename, duplicate, delete and reorder. Every action here writes the
library at once through ProtocolLibrary; the window's Cancel does not undo it, as with Save.
"""
from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (QAbstractItemDelegate, QAbstractItemView, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox, QPushButton, QStyle, QStyledItemDelegate,
                               QToolButton, QVBoxLayout)

from ...protocols.models import Protocol, cycle_sequence
from ..theme import icon
from .common import draw_grip

ROLE_NAME, ROLE_META, ROLE_LOADED, ROLE_BROKEN = Qt.UserRole + 1, Qt.UserRole + 2, Qt.UserRole + 3, Qt.UserRole + 4
ROLE_ID = Qt.UserRole + 5  # protocol id in the file ("" when missing)
LOAD_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError)


def confirm(parent, title, text, accept_text):
    """Ask before a destructive step; Cancel is the default button."""
    box = QMessageBox(QMessageBox.Warning, title, text, parent=parent)
    accept = box.addButton(accept_text, QMessageBox.DestructiveRole)
    cancel = box.addButton(QMessageBox.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is accept


def describe(data):
    """(meta line, problem) for one saved protocol's raw data; problem is "" when loadable."""
    try:
        levels, cycles = cycle_sequence(Protocol.from_dict(data))
    except LOAD_ERRORS as exc:
        return "Cannot be shown as a cycling table", str(exc) or "This protocol cannot be read."
    total = sum(duration for _level, duration in levels)
    count = f"{len(levels)} level" if len(levels) == 1 else f"{len(levels)} levels"
    return f"{count} · {total:g} s × {cycles}", ""


class SavedCycleDelegate(QStyledItemDelegate):
    """Two-line row (name, then levels · seconds per cycle × cycles) with a drag grip."""
    renameRequested = Signal(str, str)

    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self.theme = theme

    def sizeHint(self, option, index):
        return QSize(120, 42)

    def paint(self, p, opt, index):
        c = self.theme
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(opt.rect).adjusted(6, 1, -6, -1)
        loaded, broken = bool(index.data(ROLE_LOADED)), bool(index.data(ROLE_BROKEN))
        if opt.state & QStyle.State_Selected:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["accent_soft"]))
            p.drawRoundedRect(r, 5, 5)
        if loaded:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c["accent"]))
            p.drawRoundedRect(QRectF(r.left(), r.top() + 7, 3, r.height() - 14), 1.5, 1.5)
        draw_grip(p, r.left() + 11, r.center().y(), c["muted"])
        name_font = QFont(opt.font)
        if loaded:
            name_font.setWeight(QFont.DemiBold)
        p.setFont(name_font)
        p.setPen(QColor(c["faint"] if broken else c["accent"] if loaded else c["text"]))
        text = QRectF(r.left() + 26, r.top() + 4, r.width() - 32, 17)
        p.drawText(text, Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(index.data(ROLE_NAME), Qt.ElideRight, int(text.width())))
        meta_font = QFont(opt.font)
        meta_font.setPixelSize(11)
        p.setFont(meta_font)
        p.setPen(QColor(c["faint"] if broken else c["muted"]))
        p.drawText(QRectF(text.left(), text.bottom(), text.width(), 15), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(index.data(ROLE_META), Qt.ElideRight, int(text.width())))
        p.restore()

    def createEditor(self, parent, option, index):
        editor = QLineEdit(parent)
        editor.setAccessibleName("Protocol name")
        return editor

    def setEditorData(self, editor, index):
        if not editor.text():
            editor.setText(index.data(ROLE_NAME))
            editor.selectAll()

    def updateEditorGeometry(self, editor, option, index):
        r = option.rect.adjusted(28, 3, -8, 0)
        r.setHeight(min(r.height(), 22))
        editor.setGeometry(r)

    def setModelData(self, editor, model, index):
        # The list decides whether the name is allowed and renames the file; never edit the item.
        self.renameRequested.emit(index.data(ROLE_NAME), editor.text())


class SavedCycleListView(QListWidget):
    """The list itself: keyboard shortcuts and drag to reorder.

    Qt draws the drag and the drop indicator, but the drop is ours: it only reports
    (row, insert-before position) and the list re-reads the library after writing the order.
    """
    keyAction = Signal(str)
    dropRequested = Signal(int, int)
    editCancelled = Signal()

    KEYS = {(Qt.NoModifier, Qt.Key_Return): "load", (Qt.NoModifier, Qt.Key_Enter): "load",
            (Qt.KeypadModifier, Qt.Key_Enter): "load", (Qt.NoModifier, Qt.Key_F2): "rename",
            (Qt.ControlModifier, Qt.Key_D): "duplicate", (Qt.NoModifier, Qt.Key_Delete): "delete",
            (Qt.NoModifier, Qt.Key_Backspace): "delete", (Qt.AltModifier, Qt.Key_Up): "up",
            (Qt.AltModifier, Qt.Key_Down): "down"}

    def keyPressEvent(self, event):
        action = self.KEYS.get((event.modifiers(), event.key()))
        if action and self.state() != QAbstractItemView.EditingState:
            self.keyAction.emit(action)
            return
        super().keyPressEvent(event)

    def closeEditor(self, editor, hint):
        super().closeEditor(editor, hint)
        if hint == QAbstractItemDelegate.RevertModelCache:  # Esc in the name editor
            self.editCancelled.emit()

    def drop_gap(self, pos):
        """Insert-before position 0..count for a drop at pos (viewport coordinates)."""
        item = self.itemAt(pos)
        if item is None:
            return 0 if self.count() and pos.y() < self.visualItemRect(self.item(0)).top() else self.count()
        rect = self.visualItemRect(item)
        row = self.row(item)
        return row if pos.y() < rect.center().y() else row + 1

    def dropEvent(self, event):
        if event.source() is not self or self.currentRow() < 0:
            event.ignore()
            return
        # Copy, not Move: a Move result would make Qt delete the dragged row afterwards.
        event.setDropAction(Qt.CopyAction)
        event.accept()
        self.dropRequested.emit(self.currentRow(), self.drop_gap(event.position().toPoint()))


class SavedCycleList(QFrame):
    """Left column of the options window: header, list, empty hint, error line and tool strip."""
    loadRequested = Signal(str)
    renamed = Signal(str, str)      # old, new
    deleted = Signal(str)
    libraryChanged = Signal(str)    # name to select in other library views ("" for none)

    def __init__(self, library, theme, parent=None):
        super().__init__(parent, objectName="cycleSide")
        self.library, self.theme = library, theme
        self.loaded_name = ""
        self.pending_rename = None  # (old, new) committed by the name editor, not yet applied
        self.setFixedWidth(236)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(14, 10, 12, 6)
        head.addWidget(QLabel("Saved protocols", objectName="cardTitle"))
        head.addStretch()
        self.count = QLabel(objectName="muted")
        head.addWidget(self.count)
        col.addLayout(head)

        self.list = SavedCycleListView(objectName="cycleSaved")
        self.list.setAccessibleName("Saved cycling protocols")
        self.delegate = SavedCycleDelegate(theme, self.list)
        self.delegate.renameRequested.connect(self.queue_rename)
        self.list.setItemDelegate(self.delegate)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setDefaultDropAction(Qt.MoveAction)
        self.list.setDropIndicatorShown(True)
        self.list.dropRequested.connect(self.drop_at, Qt.QueuedConnection)
        self.list.itemDoubleClicked.connect(lambda *_: self.load_selected())
        self.list.currentRowChanged.connect(lambda *_: self.update_tools())
        self.list.keyAction.connect(self.run_action)
        self.list.editCancelled.connect(lambda: self.show_error(""))
        col.addWidget(self.list, 1)
        self.empty = QLabel("No saved cycles yet. Use Save protocol… to keep the current levels.",
                            objectName="muted")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.empty.setContentsMargins(14, 4, 14, 4)
        col.addWidget(self.empty, 1)
        self.error = QLabel(objectName="errorText")
        self.error.setWordWrap(True)
        self.error.setContentsMargins(14, 3, 10, 5)
        self.error.hide()
        col.addWidget(self.error)

        strip = QFrame(objectName="cycleStrip")
        row = QHBoxLayout(strip)
        row.setContentsMargins(8, 6, 8, 6)
        row.setSpacing(1)
        self.load_b = QPushButton("Load", objectName="cycleSmall")
        self.load_b.setToolTip("Load into the editor (Enter or double-click)")
        self.load_b.setAutoDefault(False)
        self.load_b.clicked.connect(self.load_selected)
        row.addWidget(self.load_b)
        row.addSpacing(4)
        self.tools = {}
        for action, kind, tip in (("rename", "pencil", "Rename (F2)"), ("duplicate", "copy", "Duplicate (Ctrl+D)"),
                                  ("delete", "trash", "Delete (Del)"), (None, None, None),
                                  ("up", "up", "Move up (Alt+↑)"), ("down", "down", "Move down (Alt+↓)")):
            if action is None:
                row.addStretch()
                continue
            button = QToolButton()
            button.setIcon(icon(kind, theme["muted"]))
            button.setIconSize(QSize(15, 15))
            button.setToolTip(tip)
            button.setAccessibleName(tip.split(" (")[0])
            button.clicked.connect(lambda _=False, a=action: self.run_action(a))
            row.addWidget(button)
            self.tools[action] = button
        col.addWidget(strip)
        self.refresh()

    # ---- contents ---------------------------------------------------------
    def names(self):
        return [self.list.item(i).data(ROLE_NAME) for i in range(self.list.count())]

    def current_name(self):
        item = self.list.currentItem()
        return item.data(ROLE_NAME) if item else ""

    def refresh(self, select=None):
        """Re-read the library. A file that cannot be read is skipped by the library, one that
        reads but is not a cycling table is listed greyed out."""
        select = self.current_name() if select is None else select
        try:
            entries = self.library.cycle_order()
        except OSError as exc:
            entries = []
            self.show_error(f"Could not read the protocol library: {exc}")
        self.list.clear()
        for name, data in entries:
            meta, problem = describe(data)
            item = QListWidgetItem(name)
            item.setData(ROLE_NAME, name)
            item.setData(ROLE_META, meta)
            item.setData(ROLE_BROKEN, bool(problem))
            item.setData(ROLE_ID, data.get("id") if isinstance(data.get("id"), str) else "")
            item.setData(ROLE_LOADED, name == self.loaded_name)
            item.setToolTip(problem or name)
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable | Qt.ItemIsDragEnabled)
            self.list.addItem(item)
            if name == select:
                self.list.setCurrentItem(item)
        n = self.list.count()
        self.count.setText(str(n) if n else "")
        self.list.setVisible(n > 0)
        self.empty.setVisible(n == 0)
        self.update_tools()

    def set_loaded(self, name):
        self.loaded_name = name or ""
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setData(ROLE_LOADED, item.data(ROLE_NAME) == self.loaded_name)

    def update_tools(self):
        item = self.list.currentItem()
        row, n = self.list.currentRow(), self.list.count()
        self.load_b.setEnabled(item is not None and not item.data(ROLE_BROKEN))
        for action in ("rename", "duplicate", "delete"):
            self.tools[action].setEnabled(item is not None)
        self.tools["up"].setEnabled(item is not None and row > 0)
        self.tools["down"].setEnabled(item is not None and row < n - 1)

    def show_error(self, text):
        self.error.setText(text)
        self.error.setVisible(bool(text))

    # ---- actions ----------------------------------------------------------
    def run_action(self, action):
        item = self.list.currentItem()
        if item is None:
            return
        if action == "load":
            self.load_selected()
        elif action == "rename":
            self.start_rename(item)
        elif action == "duplicate":
            self.duplicate_selected()
        elif action == "delete":
            self.delete_selected()
        elif action in ("up", "down"):
            self.move_selected(-1 if action == "up" else 1)

    def load_selected(self):
        item = self.list.currentItem()
        if item is None or item.data(ROLE_BROKEN):
            return
        self.show_error("")
        self.loadRequested.emit(item.data(ROLE_NAME))

    def start_rename(self, item, text=""):
        self.list.setCurrentItem(item)
        self.list.editItem(item)
        editor = self.list.indexWidget(self.list.indexFromItem(item))
        if editor is not None and text:
            editor.setText(text)

    def queue_rename(self, old, new):
        """The name editor was committed (Enter, or focus moved elsewhere).

        The rename runs on the next event-loop turn, after the view has closed the editor,
        because it rebuilds the list. finish_rename() applies it at once when the window closes.
        """
        self.pending_rename = (old, new)
        QTimer.singleShot(0, self.apply_pending_rename)

    def apply_pending_rename(self):
        pending, self.pending_rename = self.pending_rename, None
        return self.rename_to(*pending) if pending else True

    def finish_rename(self):
        """Commit a name that is still being typed and apply any rename that is waiting.

        Called before OK or Cancel closes the window, so the card sees the library as it is.
        Returns False when the name was refused (the reason is shown and the editor reopens).
        """
        editor = self.list.indexWidget(self.list.currentIndex())
        if self.list.state() == QAbstractItemView.EditingState and editor is not None:
            self.list.commitData(editor)
            self.list.closeEditor(editor, QAbstractItemDelegate.NoHint)
        return self.apply_pending_rename()

    def rename_to(self, old, new):
        """Rename in the library. Returns False when the name is refused."""
        if new == old:
            self.show_error("")
            return True
        problem = self.library.name_problem(new, current=old)
        if not problem:
            try:
                self.library.rename(old, new)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                problem = f"This name cannot be used. Choose a different name. ({_reason(exc)})"
        item = next((self.list.item(i) for i in range(self.list.count())
                     if self.list.item(i).data(ROLE_NAME) == old), None)
        if problem:
            self.show_error(problem)
            if item is not None:  # keep the editor open on the refused name
                QTimer.singleShot(0, lambda: self.list.isVisible() and self.start_rename(item, new))
            return False
        self.show_error("")
        if self.loaded_name == old:
            self.loaded_name = new
        self.refresh(select=new)
        self.renamed.emit(old, new)
        self.libraryChanged.emit(new)
        return True

    def duplicate_selected(self):
        name = self.current_name()
        order = self.names()
        try:
            copy = self.library.duplicate(name)
            order.insert(order.index(name) + 1, copy)
            self.library.save_cycle_order(order)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.show_error(file_problem(exc))
            self.refresh()
            return
        self.show_error("")
        self.refresh(select=copy)
        self.libraryChanged.emit(copy)

    def delete_selected(self):
        name = self.current_name()
        if not confirm(self, "Delete cycling protocol",
                       f"Delete “{name}” from the protocol library? This cannot be undone.", "Delete"):
            return
        order = self.names()
        row = order.index(name)
        order.remove(name)
        try:
            self.library.delete(name)
        except OSError as exc:
            self.show_error(file_problem(exc))
            self.refresh()
            return
        # The protocol is gone: the order file only affects the list, so a failure there is
        # reported but the rest of the deletion still happens.
        try:
            self.library.save_cycle_order(order)
            self.show_error("")
        except OSError as exc:
            self.show_error(file_problem(exc))
        following = order[min(row, len(order) - 1)] if order else ""
        self.refresh(select=following)
        if self.loaded_name == name:
            self.loaded_name = ""
        self.deleted.emit(name)
        self.libraryChanged.emit("")

    def move_selected(self, step):
        order, row = self.names(), self.list.currentRow()
        if not 0 <= row + step < len(order):
            return
        order.insert(row + step, order.pop(row))
        self.write_order(order, order[row + step])

    def drop_at(self, row, gap):
        """Move row so that it lands before the item that was at `gap` (gap == count: last)."""
        order = self.names()
        if not 0 <= row < len(order):
            return
        dst = gap if gap <= row else gap - 1
        if dst == row:
            return
        order.insert(dst, order.pop(row))
        self.write_order(order, order[dst])

    def write_order(self, order, select):
        try:
            self.library.save_cycle_order(order)
        except OSError as exc:
            self.show_error(file_problem(exc))
            self.refresh(select=select)
            return
        self.refresh(select=select)
        # The order file stores protocol IDs, so two protocols with the same ID (an exported
        # file imported again) keep their relative order, and a file without an ID stays last.
        self.show_error("" if self.names() == order else self.unkept_move_reason(select, order))

    def unkept_move_reason(self, name, wanted):
        """Why moving `name` to give the order `wanted` did not stick (the list now shows the kept order)."""
        shown = self.names()
        ids = {self.list.item(i).data(ROLE_NAME): self.list.item(i).data(ROLE_ID) for i in range(self.list.count())}
        pid = ids.get(name, "")
        if not pid:
            return ("This protocol file has no ID, so its position cannot be saved. "
                    "Duplicate it to get a copy that can be moved.")
        for twin, other in ids.items():
            swapped = (wanted.index(name) < wanted.index(twin)) != (shown.index(name) < shown.index(twin))
            if other == pid and twin != name and swapped:
                return (f"This protocol shares its ID with “{twin}” (likely an imported copy), so their order "
                        "cannot be changed. Duplicate it to get a separate copy.")
        blocker = next((n for n, other in ids.items() if not other), None)
        if blocker is not None:
            return (f"“{blocker}” has no ID, so its position cannot be saved. "
                    "Duplicate it to get a copy that can be moved.")
        return "The new order could not be kept."

    def add_saved(self, name):
        """A protocol was saved from the editor: a new name goes to the end of the list."""
        order = self.names()
        if name not in order:
            try:
                self.library.save_cycle_order([*order, name])
            except OSError as exc:
                self.show_error(file_problem(exc))
        self.loaded_name = name
        self.refresh(select=name)


def _reason(exc):
    return (exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)) or type(exc).__name__


def file_problem(exc):
    """Short message for a failed library write, without the full path of the file."""
    return f"Could not update the protocol library: {_reason(exc)}"
