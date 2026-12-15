"""Two presentations of the panel's photo model, with one shared selection."""
from PySide6.QtCore import QEvent, QPersistentModelIndex, Qt, QTimer
from PySide6.QtWidgets import (QApplication, QLabel, QListView, QListWidget, QMenu, QSizePolicy,
                               QToolButton, QVBoxLayout, QWidget)


class RecentPhotos(QWidget):
    def __init__(self, panel, source=None):
        super().__init__()
        self.panel = panel
        self.button = QToolButton(text="Recent photos ▾")
        self.button.setFixedHeight(20)
        self.button.setStyleSheet("QToolButton {border:1px solid #c0cedd;border-radius:4px;"
                                  "font:bold 11px;padding:0;min-height:0}")
        self.button.clicked.connect(self.show_popup)
        self.title = QLabel("Recent photos", objectName="cardTitle")
        self.title.setFixedHeight(20)
        self.list = QListWidget() if source is None else QListView()
        self.source = self.list if source is None else source
        self.popup = None  # The panel is not attached to its top-level window yet.
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.button, 0, Qt.AlignRight if source is None else Qt.AlignLeft)
        layout.addWidget(self.title)
        layout.addWidget(self.list, 1)
        layout.setAlignment(Qt.AlignTop)
        self.setMinimumHeight(20)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        if source is None:
            self.button.setFixedWidth(102)
        if source is not None:
            self.list.setModel(source.model())
            self.list.setSelectionModel(source.selectionModel())
        self.list.setAccessibleName("Recent photos")
        self.list.setStyleSheet("QListView::item {padding:4px 6px} QListView {font-size:12px}")
        self.list.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.clicked.connect(lambda index: panel.select_photo(self.source.item(index.row())))
        self.list.doubleClicked.connect(lambda index: panel.open_photo(self.source.item(index.row())))
        self.title.hide()
        self.list.hide()

    def dismiss(self):
        if self.popup and self.popup.isVisible():
            self.popup.close()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Changing child visibility during the parent grid's layout invalidates
        # the geometry of siblings still waiting to be positioned.
        QTimer.singleShot(0, self, self.update_mode)

    def update_mode(self):
        row = max(24, self.list.fontMetrics().height() + 8, self.list.sizeHintForRow(0))
        inline = self.height() >= 22 + 2 * self.list.frameWidth() + 3 * row
        if inline:
            self.dismiss()
        self.button.setVisible(not inline)
        self.title.setVisible(inline)
        self.list.setVisible(inline)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.EnabledChange and not self.isEnabled():
            self.dismiss()

    def hideEvent(self, event):
        self.dismiss()
        super().hideEvent(event)

    def restore_focus(self):
        owner = self.window()
        # activeWindow() can be None while the menu itself has native focus.
        if (QApplication.applicationState() == Qt.ApplicationActive and owner.isVisible()
                and QApplication.focusWindow() in (owner.windowHandle(), self.popup.windowHandle())):
            owner.activateWindow()

    def show_popup(self):
        if not self.button.isVisible() or not self.isEnabled():
            return
        owner = self.window()
        if self.popup is None:
            self.popup = QMenu(owner)
            self.popup.aboutToHide.connect(self.restore_focus)
            self.popup.setToolTipsVisible(True)
        menu = self.popup
        menu.clear()
        menu.setWindowFlag(Qt.WindowStaysOnTopHint, bool(owner.windowFlags() & Qt.WindowStaysOnTopHint))
        area = self.button.screen().availableGeometry()
        width = min(310, area.width())
        menu.setFixedWidth(width)
        for row in range(self.source.count()):
            item = self.source.item(row)
            label = menu.fontMetrics().elidedText(item.text(), Qt.ElideMiddle, width - 68)
            action = menu.addAction(label.replace("&", "&&"))
            action.setToolTip(item.toolTip())
            action.setCheckable(True)
            action.setChecked(item.isSelected())
            # A new snapshot may shift the row while the menu is open.
            index = QPersistentModelIndex(self.source.indexFromItem(item))
            action.triggered.connect(lambda checked, i=index: self.queue_selection(i))
        if not menu.actions():
            menu.addAction("No recent photos").setEnabled(False)
        anchor = self.button.mapToGlobal(self.button.rect().bottomRight())
        height = menu.sizeHint().height()
        x, y = anchor.x() - width + 1, anchor.y() + 1
        if y + height > min(area.bottom(), owner.geometry().bottom()) + 1:
            y -= height + self.button.height()
        anchor.setX(max(area.left(), min(x, area.right() - width + 1)))
        anchor.setY(max(area.top(), min(y, area.bottom() - height + 1)))
        menu.popup(anchor)

    def queue_selection(self, index):
        self.dismiss()
        # Return to Qt before pausing Live or decoding a file on the UI thread.
        QTimer.singleShot(0, self, lambda: self.select(index))

    def select(self, index):
        if index.isValid() and self.isEnabled():
            self.source.setCurrentRow(index.row())
            self.panel.select_photo(self.source.item(index.row()))
