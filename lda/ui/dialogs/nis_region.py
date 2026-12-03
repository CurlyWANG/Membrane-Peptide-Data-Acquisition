"""Choose a rectangle in a frozen NIS preview."""
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QRubberBand, QVBoxLayout


class RegionImage(QLabel):
    def __init__(self, pixmap):
        super().__init__()
        self.setPixmap(pixmap)
        self.setFixedSize(pixmap.size())
        self.setCursor(Qt.CrossCursor)
        self.band = QRubberBand(QRubberBand.Rectangle, self)
        self.origin = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.origin = event.position().toPoint()
            self.band.setGeometry(QRect(self.origin, self.origin))
            self.band.show()

    def mouseMoveEvent(self, event):
        if self.origin is not None:
            self.band.setGeometry(QRect(self.origin, event.position().toPoint()).normalized().intersected(self.rect()))

    def mouseReleaseEvent(self, event):
        self.mouseMoveEvent(event)
        self.origin = None


def select_region(image, parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Select microscope image area")
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("Drag around the live microscope image, then click OK."))
    bounds = parent.screen().availableGeometry().size() * 0.8
    preview = QPixmap.fromImage(image).scaled(image.size().boundedTo(bounds), Qt.KeepAspectRatio, Qt.SmoothTransformation)
    canvas = RegionImage(preview)
    layout.addWidget(canvas)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    def accept_selection():
        rect = canvas.band.geometry()
        if canvas.band.isVisible() and min(rect.width(), rect.height()) >= 4:
            dialog.accept()
    buttons.accepted.connect(accept_selection)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec() == QDialog.Accepted:
        r = canvas.band.geometry()
        sx, sy = image.width() / canvas.width(), image.height() / canvas.height()
        return QRect(round(r.x()*sx), round(r.y()*sy), round(r.width()*sx), round(r.height()*sy)).intersected(image.rect())
