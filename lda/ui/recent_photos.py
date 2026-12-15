"""Two presentations of the panel's photo model, with one shared selection."""
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import (QLabel, QListView, QListWidget, QSizePolicy,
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
        self.popup = QListView(self)
        self.popup.installEventFilter(self)
        self.popup.hide()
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
        for view in (self.list, self.popup):
            if view is not self.source:
                view.setModel(self.source.model())
                view.setSelectionModel(self.source.selectionModel())
            view.setAccessibleName("Recent photos")
            view.setStyleSheet("QListView::item {padding:4px 6px} QListView {font-size:12px}")
            view.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            view.setTextElideMode(Qt.ElideMiddle)
            view.clicked.connect(self.select)
            view.doubleClicked.connect(lambda index: panel.open_photo(self.source.item(index.row())))
        self.title.hide()
        self.list.hide()

    def eventFilter(self, obj, event):
        if obj is self.popup and event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Escape:
                self.dismiss()
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and obj.currentIndex().isValid():
                self.select(obj.currentIndex())
                return True
        return super().eventFilter(obj, event)

    def dismiss(self):
        if self.popup.isVisible():
            self.popup.hide()
            self.window().activateWindow()

    def select(self, index):
        self.dismiss()
        self.panel.select_photo(self.source.item(index.row()))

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
        self.popup.hide()
        super().hideEvent(event)

    def show_popup(self):
        if not self.button.isVisible() or not self.isEnabled():
            return
        owner = self.window()
        popup = self.popup
        flags = Qt.Popup | (owner.windowFlags() & Qt.WindowStaysOnTopHint)
        popup.setParent(owner, flags)
        area = self.button.screen().availableGeometry()
        anchor = self.button.mapToGlobal(self.button.rect().bottomRight())
        width = min(310, area.width())
        height = min(240, area.height(), max(52, 26 * self.source.count() + 8))
        x, y = anchor.x() - width + 1, anchor.y() + 1
        if y + height > min(area.bottom(), owner.geometry().bottom()) + 1:
            y -= height + self.button.height()
        popup.setGeometry(max(area.left(), min(x, area.right() - width + 1)),
                          max(area.top(), min(y, area.bottom() - height + 1)), width, height)
        popup.show()
        popup.setFocus()
