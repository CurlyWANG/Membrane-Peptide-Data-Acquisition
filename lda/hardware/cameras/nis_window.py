"""Read-only preview of an existing NIS-Elements F window using Qt Multimedia."""
from PySide6.QtCore import QObject
from PySide6.QtMultimedia import QMediaCaptureSession, QVideoSink, QWindowCapture


class NisPreview(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.session = QMediaCaptureSession(self)
        self.capture = QWindowCapture(self)
        self.sink = QVideoSink(self)
        self.session.setWindowCapture(self.capture)
        self.session.setVideoSink(self.sink)

    def start(self):
        windows = [window for window in self.capture.capturableWindows()
                   if window.description().startswith("NIS-Elements F")]
        if len(windows) != 1:
            raise RuntimeError("Open one NIS-Elements F window, select Live and leave it unminimized.")
        self.capture.setWindow(windows[0])
        self.capture.start()

    def frame(self):
        if self.capture.error() != QWindowCapture.Error.NoError:
            raise RuntimeError(self.capture.errorString() or "Window capture failed.")
        return self.sink.videoFrame().toImage()

    def stop(self):
        self.capture.stop()
        self.session.setWindowCapture(None)
        self.session.setVideoSink(None)
